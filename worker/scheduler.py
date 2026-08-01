"""When to ask each feed, and in what order, inside one shared budget.

Three kinds of request compete for the bucket in worker/ratelimit.py:

  0  regular polls and retries after a failure
  1  a quick re-check when the feed had not refreshed yet
  2  the daily timetable download

The scheduler always hands out whichever job can start soonest, breaking ties
by that order. A re-check is only worth anything if it goes out on time, so
one that would have to wait for a token is dropped rather than queued.

Regular polls keep a fixed rhythm per feed (the "cadence"), staggered across
feeds at start so they do not all fire together. Retries and re-checks are
extra polls on top of it and do not move it.
"""

from dataclasses import dataclass

from worker import health, outcome
from worker.ratelimit import TokenBucket

REALTIME = 'realtime'
STATIC = 'static'

REGULAR = 0
RECHECK = 1
DOWNLOAD = 2


@dataclass
class Job:
    kind: str
    feed_id: str
    due: float
    priority: int
    start: float = 0.0  # due, or later if the bucket is empty


@dataclass
class _Timing:
    cadence_due: float
    extra_due: float | None = None
    extra_priority: int = REGULAR
    retry_step: int = 0
    rechecks: int = 0
    static_due: float | None = None


class Scheduler:
    def __init__(self, polling, feed_ids, now, static_due=None, last_request_at=None):
        self.polling = polling
        self.bucket = TokenBucket(polling.rate_limit_per_minute, polling.burst, now, last_request_at)
        self.throttle_streak = 0

        gap = polling.interval_s / max(len(feed_ids), 1)
        self.timing = {
            feed_id: _Timing(cadence_due=now + i * gap,
                             static_due=(static_due or {}).get(feed_id))
            for i, feed_id in enumerate(feed_ids)
        }

    # ── Choosing ──────────────────────────────────────────────────────────

    def next_job(self, now):
        """The job to run next, with `start` set to when it may go out."""
        token_at = self.bucket.available_at(now)
        best = None

        for feed_id, timing in self.timing.items():
            jobs = [Job(REALTIME, feed_id, timing.cadence_due, REGULAR)]

            if timing.extra_due is not None:
                if timing.extra_priority == RECHECK and token_at > timing.extra_due:
                    timing.extra_due = None  # the budget has no room for it on time
                else:
                    jobs.append(Job(REALTIME, feed_id, timing.extra_due, timing.extra_priority))

            if timing.static_due is not None:
                jobs.append(Job(STATIC, feed_id, timing.static_due, DOWNLOAD))

            for job in jobs:
                job.start = max(job.due, token_at)
                if best is None or (job.start, job.priority, job.due) < (best.start, best.priority, best.due):
                    best = job

        return best

    def begin(self, job, now):
        """Spend the token for `job`. False if it is not time yet."""
        if now < job.start or not self.bucket.take(now):
            return False
        timing = self.timing[job.feed_id]
        if job.kind == REALTIME and job.priority != REGULAR and timing.extra_due == job.due:
            timing.extra_due = None
        return True

    # ── After a request ───────────────────────────────────────────────────

    def interval_for(self, state):
        if state == health.DOWN:
            return self.polling.down_interval_s
        if state == health.OFF_HOURS:
            return self.polling.off_hours_interval_s
        return self.polling.interval_s

    def realtime_done(self, feed_id, result, state, now):
        """
        Plan the next polls of one feed from what this one said.

        `state` is the feed's health after this poll, which sets the rhythm: a
        feed that is down or off hours is asked every few minutes, which is
        enough to notice it coming back.
        """
        timing = self.timing[feed_id]
        interval = self.interval_for(state)

        # Only the regular poll moves the rhythm. Stepping from the old due
        # time rather than from now keeps the stagger between feeds.
        if timing.cadence_due <= now:
            timing.cadence_due += interval
            if timing.cadence_due <= now:
                timing.cadence_due = now + interval

        timing.extra_due = None
        if result != outcome.THROTTLED:
            self.throttle_streak = 0

        if result == outcome.THROTTLED:
            self._throttled(now)
            # No quick retries into a server that just asked for quiet.
            timing.retry_step = len(self.polling.retry_backoff_s)
        elif result == outcome.FAILED:
            backoff = self.polling.retry_backoff_s
            if state != health.DOWN and timing.retry_step < len(backoff):
                self._extra(timing, now + backoff[timing.retry_step], REGULAR)
                timing.retry_step += 1
        elif result == outcome.UNCHANGED:
            timing.retry_step = 0
            if timing.rechecks < self.polling.unchanged_rechecks_per_cycle:
                self._extra(timing, now + self.polling.unchanged_recheck_s, RECHECK)
                timing.rechecks += 1
        else:  # OK or EMPTY: a new build of the feed
            timing.retry_step = 0
            timing.rechecks = 0

    def static_done(self, feed_id, ok, now, next_refresh_at, throttled=False):
        timing = self.timing[feed_id]
        if throttled:
            self._throttled(now)
        elif ok:
            self.throttle_streak = 0
        timing.static_due = next_refresh_at if ok else now + self.polling.static_retry_s

    def _extra(self, timing, due, priority):
        # Never schedule an extra poll after the regular one it would duplicate.
        if due < timing.cadence_due:
            timing.extra_due = due
            timing.extra_priority = priority

    def _throttled(self, now):
        """A 429 holds the whole budget, harder each time in a row."""
        self.throttle_streak += 1
        wait = min(self.polling.throttled_backoff_s * 2 ** (self.throttle_streak - 1),
                   self.polling.throttled_backoff_max_s)
        self.bucket.hold(now + wait)
