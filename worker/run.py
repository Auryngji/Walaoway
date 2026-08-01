"""The worker's loop: ask the scheduler what is next, do it, write it down.

Single-threaded on purpose. At four requests a minute there is nothing to do
in parallel, and one thread means the budget, the feed states and the
database are never touched by two things at once.

After every poll it places the buses on their routes, works out arrivals and
rewrites the phones' files for that feed's regions (worker/publish.py).

Between polls it keeps house: raw files pruned daily; medians and uptime
refreshed hourly; and nightly at storage.nightly_at, a full recompute, sample
pruning and a backup. None of that spends the request budget.
"""

import logging
import os
import time
import zipfile
from dataclasses import dataclass

from worker import adapters, aggregate, backup, fetch, outcome
from worker.catalog import Catalog
from worker.db import Database, Poll
from worker.health import FeedHealth
from worker.learn import Learner
from worker.matching import Matcher
from worker.network import Network
from worker.predict import Predictor
from worker.protobuf import DecodeError
from worker.publish import Publisher
from worker.rawstore import RawStore
from worker.schedule import Schedule
from worker.scheduler import REALTIME, Scheduler
from worker.timetable import (ServiceClock, Timetable, TimetableError, TimetableStore,
                              local_date, next_local_time)
from worker.validate import validate

log = logging.getLogger('walaoway.worker')

# A timetable is rebuilt about daily; one this old is refetched at start.
STATIC_STALE_S = 20 * 3600

# How often the heartbeat URL is called, when one is set. A monitor that hears
# nothing for a few of these knows the worker has stopped.
HEARTBEAT_EVERY_S = 300


@dataclass(frozen=True)
class Held:
    """A feed's last good answer: what the phones are shown when it goes quiet."""
    vehicles: list
    header_timestamp: int | None
    received_at: float


class Worker:
    def __init__(self, config, data_dir, get=fetch.get, clock=time.time, heartbeat_url=None):
        self.config = config
        self.get = get
        self.clock = clock
        self.feeds = {feed.id: feed for feed in config.enabled_feeds}

        os.makedirs(data_dir, exist_ok=True)
        self.data_dir = data_dir
        self.db = Database(os.path.join(data_dir, 'walaoway.sqlite3'))
        self.raw = RawStore(os.path.join(data_dir, 'raw'), config.storage.raw_retention_days,
                            config.timezone_offset_s)
        self.timetables = TimetableStore(os.path.join(data_dir, 'static'))
        self.service = ServiceClock(config)

        self.adapters = {feed_id: adapters.build(feed) for feed_id, feed in self.feeds.items()}
        self.health = {feed_id: FeedHealth(config.polling, config.vehicles.hide_after_s)
                       for feed_id in self.feeds}
        self.learner = Learner(config)
        self.matcher = Matcher(config)
        self.predictor = Predictor(config)
        self.predictor.use_learned(aggregate.trusted(self.db, config.prediction.min_samples))
        self.publisher = Publisher(config, os.path.join(data_dir, 'public', 'v1'))
        self.catalogs = {}
        self.schedules = {}
        self.last_good = {}
        self.matches = {}
        self.states = {}
        self.pruned_on = None
        self.heartbeat_url = heartbeat_url
        self.last_heartbeat = float('-inf')

        now = clock()
        self.hour = int(now // 3600)
        self.nightly_due = next_local_time(now, config.storage.nightly_at, config.timezone_offset_s)
        self.scheduler = Scheduler(config.polling, list(self.feeds), now,
                                   static_due=self._load_timetables(now),
                                   last_request_at=self.db.last_request_at())
        self._chore('publishing regions', self.publisher.regions, self.catalogs, now)

    def _use_archive(self, feed_id, data, timetable):
        """Hand a feed's timetable to everything that reads it."""
        self.service.use(feed_id, timetable)
        # Each reader stands alone: a timetable too broken for one of them
        # still serves the others, until the next one arrives.
        unreadable = (KeyError, ValueError, zipfile.BadZipFile)
        try:
            network = Network.read(data, self.config.vehicles.off_route_m)
        except unreadable as err:
            log.warning('%s: shapes unreadable; nothing learned or matched (%s)', feed_id, err)
            return
        self.learner.use(feed_id, network)
        try:
            catalog = Catalog.read(feed_id, data, network)
        except unreadable as err:
            log.warning('%s: routes unreadable; nothing matched or published (%s)', feed_id, err)
        else:
            self.matcher.use(feed_id, network, catalog)
            self.catalogs[feed_id] = catalog
        try:
            self.schedules[feed_id] = Schedule.read(data, timetable, self.config.timezone_offset_s)
        except unreadable as err:
            log.warning('%s: stop times unreadable; no timetable fallback (%s)', feed_id, err)

    def _load_timetables(self, now):
        """Read what is on disk; say when each feed next needs a download."""
        due = {}
        for feed_id in self.feeds:
            data = self.timetables.load(feed_id)
            if data:
                try:
                    self._use_archive(feed_id, data, Timetable.read(data))
                except TimetableError as err:
                    log.warning('%s: timetable on disk is unreadable (%s); fetching a new one', feed_id, err)
                    data = None
            fetched_at = self.timetables.fetched_at(feed_id) if data else None
            if fetched_at is None or now - fetched_at > STATIC_STALE_S:
                due[feed_id] = now
            else:
                due[feed_id] = self._next_refresh(now)
        return due

    def _next_refresh(self, now):
        return next_local_time(now, self.config.polling.static_refresh_at, self.config.timezone_offset_s)

    # ── The loop ──────────────────────────────────────────────────────────

    def run(self, stop):
        """Until `stop` (a threading.Event) is set."""
        log.info('worker started: %s', ', '.join(self.feeds))
        while not stop.is_set():
            wait = self.tick()
            if wait:
                stop.wait(min(wait, 5.0))
        log.info('worker stopped')
        self.db.close()

    def tick(self):
        """Run the next job if it is due. Returns seconds until one might be."""
        now = self.clock()
        self._housekeeping(now)

        job = self.scheduler.next_job(now)
        if job is None:
            return 5.0
        if job.start > now:
            return job.start - now
        if not self.scheduler.begin(job, now):
            return 0.5

        if job.kind == REALTIME:
            self._poll(job.feed_id, now)
        else:
            self._download(job.feed_id, now)
        return 0.0

    def _heartbeat(self, now):
        """
        Call the monitor's URL: a dead man's switch that any uptime service
        with "heartbeat" or "push" checks provides. Outside the request
        budget, which is for data.gov.my only.
        """
        if not self.heartbeat_url or now - self.last_heartbeat < HEARTBEAT_EVERY_S:
            return
        self.last_heartbeat = now
        try:
            self.get(self.heartbeat_url, 10, self.config.polling.user_agent)
        except fetch.FetchError as err:
            log.warning('heartbeat not delivered: %s', err)

    def _housekeeping(self, now):
        self._heartbeat(now)
        today = local_date(now, self.config.timezone_offset_s)
        if today != self.pruned_on:
            self.pruned_on = today
            for path in self.raw.prune(now):
                log.info('pruned %s', path)

        hour = int(now // 3600)
        if hour != self.hour:
            self.hour = hour
            self._chore('hourly', self._hourly, now)

        if now >= self.nightly_due:
            self.nightly_due = next_local_time(now, self.config.storage.nightly_at, self.config.timezone_offset_s)
            self._chore('nightly', self._nightly, now)

    def _chore(self, name, work, *args):
        # A failed chore is logged, not fatal: the buses matter more than the books.
        try:
            work(*args)
        except Exception:
            log.exception('%s failed', name)

    def _hourly(self, now):
        buckets = aggregate.recompute(self.db, now, self.config.learning)
        hours = aggregate.roll_up_uptime(self.db, now)
        self.predictor.use_learned(aggregate.trusted(self.db, self.config.prediction.min_samples))
        self.predictor.forget_before(now - 600)
        log.info('hourly: %d medians recomputed, %d feed-hours of uptime summarised', buckets, hours)

    def _nightly(self, now):
        buckets = aggregate.recompute(self.db, now, self.config.learning, full=True)
        pruned = aggregate.prune_samples(self.db, now, self.config.learning)
        path = backup.nightly(self.db.path, os.path.join(self.data_dir, 'backups'), now,
                              self.config.timezone_offset_s, self.config.storage.backups_kept)
        log.info('nightly: %d medians recomputed, %d samples pruned, backup %s', buckets, pruned, path)
        ran, ok, output = backup.offsite(path)
        if ran and ok:
            log.info('off-site copy done')
        elif ran:
            log.error('off-site copy failed: %s', output[-500:])

    # ── One live poll ─────────────────────────────────────────────────────

    def _poll(self, feed_id, asked_at):
        feed = self.feeds[feed_id]
        feed_health = self.health[feed_id]
        polling = self.config.polling

        try:
            response = self.get(feed.realtime_url, polling.request_timeout_s, polling.user_agent)
        except fetch.FetchError as err:
            result = outcome.THROTTLED if err.status == 429 else outcome.FAILED
            self._settle(feed_id, result, self.clock(), Poll(
                asked_at, feed_id, 'realtime', result, http_status=err.status,
                latency_ms=err.latency_ms, error=str(err)), error=str(err))
            return

        received_at = self.clock()
        try:
            reading = self.adapters[feed_id].parse(response.body, received_at)
        except DecodeError as err:
            error = f'unreadable feed: {err}'
            self._settle(feed_id, outcome.FAILED, received_at, Poll(
                asked_at, feed_id, 'realtime', outcome.FAILED, http_status=response.status,
                latency_ms=response.latency_ms, error=error), error=error)
            return

        kept, rejected = validate(reading.vehicles, boxes=self.config.bounds_of(feed_id),
                                  now=received_at, vehicles_config=self.config.vehicles)
        result = outcome.classify(reading.header_timestamp, feed_health.header_timestamp, len(kept))

        if result == outcome.OK:
            self.last_good[feed_id] = Held(kept, reading.header_timestamp, received_at)
            self.raw.write(feed_id, kept, received_at)
            self.db.add_samples(self.learner.observe(feed_id, kept))
            self.matches[feed_id] = self.matcher.match(feed_id, kept)
        if rejected:
            log.debug('%s: dropped %s', feed_id, _rejections(rejected))

        self._settle(feed_id, result, received_at, Poll(
            asked_at, feed_id, 'realtime', result, http_status=response.status,
            vehicle_count=len(kept), rejected_count=sum(rejected.values()),
            header_timestamp=reading.header_timestamp, latency_ms=response.latency_ms),
            header_timestamp=reading.header_timestamp, vehicle_count=len(kept),
            newest=max((bus.position_timestamp for bus in kept), default=None))

    def _settle(self, feed_id, result, now, poll, error=None, header_timestamp=None,
                vehicle_count=0, newest=None):
        """Record a poll's outcome everywhere it matters, and plan the next."""
        in_service = self.service.in_service(feed_id, now)
        self.health[feed_id].record(result, now, header_timestamp=header_timestamp, vehicle_count=vehicle_count,
                                    newest_position=newest, error=error, in_service=in_service)
        state, reason = self.health[feed_id].state(now, in_service)
        self.scheduler.realtime_done(feed_id, result, state, now)
        self.db.log_poll(poll)

        was = self.states.get(feed_id)
        self.states[feed_id] = state
        if state != was:
            log.info('%s: %s -> %s%s', feed_id, was or 'start', state, f' ({reason})' if reason else '')
        log.debug('%s: %s, %s kept, state %s', feed_id, result, vehicle_count, state)
        self._chore('publishing', self._publish, feed_id, now)

    # ── Publishing ────────────────────────────────────────────────────────

    def _publish(self, feed_id, now):
        """Rewrite the live files of every region this feed is in, and status.json."""
        status = self.status(now)
        hide_after = self.config.vehicles.hide_after_s
        for region in self.config.regions:
            if feed_id not in region.feeds:
                continue
            # The last good answer, as long as its buses are young enough to show.
            matches = {fid: [m for m in self.matches.get(fid, [])
                             if m.vehicle.position_timestamp and now - m.vehicle.position_timestamp <= hide_after]
                       for fid in region.feeds}
            boards = {}
            for fid in region.feeds:
                catalog = self.catalogs.get(fid)
                if catalog is None:
                    continue
                by_direction = {}
                for m in matches[fid]:
                    if m.direction is not None:
                        by_direction.setdefault(id(m.direction), []).append(m)
                for route in catalog.routes.values():
                    for direction in route.directions:
                        boards[(fid, route.id, direction.id)] = self.predictor.board(
                            fid, route, direction, by_direction.get(id(direction), []), now,
                            self.schedules.get(fid), status[fid]['state'])
            self.publisher.region(region, self.catalogs, matches, boards, status, now)
        self.publisher.status(status, now)

    # ── One timetable download ────────────────────────────────────────────

    def _download(self, feed_id, asked_at):
        feed = self.feeds[feed_id]
        polling = self.config.polling
        next_refresh = self._next_refresh(asked_at)

        try:
            response = self.get(feed.static_url, polling.static_timeout_s, polling.user_agent)
        except fetch.FetchError as err:
            log.warning('%s: timetable download failed: %s', feed_id, err)
            self.scheduler.static_done(feed_id, False, self.clock(), next_refresh, throttled=err.status == 429)
            self.db.log_poll(Poll(asked_at, feed_id, 'static',
                                  outcome.THROTTLED if err.status == 429 else outcome.FAILED,
                                  http_status=err.status, latency_ms=err.latency_ms, error=str(err)))
            return

        try:
            timetable = self.timetables.save(feed_id, response.body, fetched_at=self.clock())
        except TimetableError as err:
            log.warning('%s: downloaded timetable refused: %s', feed_id, err)
            self.scheduler.static_done(feed_id, False, self.clock(), next_refresh)
            self.db.log_poll(Poll(asked_at, feed_id, 'static', outcome.FAILED, http_status=response.status,
                                  latency_ms=response.latency_ms, error=f'refused: {err}'))
            return

        self._use_archive(feed_id, response.body, timetable)
        self._chore('publishing regions', self.publisher.regions, self.catalogs, self.clock())
        self.scheduler.static_done(feed_id, True, self.clock(), next_refresh)
        self.db.log_poll(Poll(asked_at, feed_id, 'static', outcome.OK, http_status=response.status,
                              latency_ms=response.latency_ms))
        log.info('%s: timetable updated (%d KB)', feed_id, len(response.body) // 1024)

    # ── What the publisher will read ──────────────────────────────────────

    def status(self, now=None):
        """Each feed's state and freshness, the facts behind status.json."""
        now = self.clock() if now is None else now
        out = {}
        for feed_id, feed_health in self.health.items():
            state, reason = feed_health.state(now, self.service.in_service(feed_id, now))
            out[feed_id] = {
                'name': self.feeds[feed_id].name,
                'state': state,
                'reason': reason,
                'last_success_at': feed_health.last_success_at,
                'last_data_timestamp': feed_health.last_data_timestamp,
                'vehicle_count': feed_health.vehicle_count,
            }
        return out


def _rejections(rejected):
    """"future: 1, too_old: 3"."""
    return ', '.join(f'{reason}: {count}' for reason, count in sorted(rejected.items()))
