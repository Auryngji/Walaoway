"""Replay a recorded day, and measure the arrival times against what happened.

    python -m worker.replay 2026-09-30 [--data-dir data] [--out report.json]

The raw files hold every position that changed; replayed in order they
rebuild what each poll saw. Each poll goes through the same matching and
prediction the worker runs, and every arrival predicted for a stop is kept
until that bus passes the stop, when the prediction is scored against the
passing time. A bus that leaves its line before reaching the stop leaves its
predictions unscored, and they are counted as such.

Strategies, scored on the same polls:

  reported          the bus's reported speed, else 19 km/h: no learning, as
                    the app works without the recorder
  flat              19 km/h everywhere
  blend             the mean of the bus's average speed along its line since
                    its run began and 19 km/h
  learned+reported  learned medians first, then as `reported`
  learned+blend     learned medians first, then as `blend`

Learned medians must not come from the bus being predicted, so the fleet is
split in two by vehicle and each half is predicted from medians the other
half taught, on the same day. That is kinder than production, which learns
from earlier days, so read it as what learning can reach, not a promise.

--from-hour/--to-hour score only predictions made in that window of the day
(local hours; 26 is 02:00 the next morning), for testing a choice on hours
it was not chosen on.

Positions arrive tens of seconds old, so a bus can pass a stop between
reporting and being shown. Those are counted, with how many a board would
have hidden had it dropped every arrival already due, and how many arrivals
that would have hidden wrongly, for buses already due but not yet there.

Deterministic: the same files give the same report, to the byte.
"""

import argparse
import datetime
import gzip
import json
import os
import statistics
import sys
import zlib
from itertools import groupby

from worker import config as config_module
from worker.aggregate import robust
from worker.catalog import Catalog
from worker.learn import Learner
from worker.matching import Matcher
from worker.model import VehiclePosition
from worker.network import Network
from worker.predict import DUE_GRACE_S, Predictor
from worker.timetable import TimetableStore

STRATEGIES = {
    'reported': {'use_learned': False, 'speed_source': 'reported'},
    'flat': {'use_learned': False, 'speed_source': 'flat'},
    'blend': {'use_learned': False, 'speed_source': 'blend'},
    'learned+reported': {'use_learned': True, 'speed_source': 'reported'},
    'learned+blend': {'use_learned': True, 'speed_source': 'blend'},
}
HORIZONS = ((0, 2), (2, 5), (5, 10), (10, 15), (15, 25))


def fold(vehicle_id):
    return zlib.crc32(vehicle_id.encode('utf-8')) % 2


def read_polls(path, hide_after_s):
    """[(received_at, [VehiclePosition])]: what each poll held, rebuilt from the changes."""
    with gzip.open(path, 'rt', encoding='utf-8') as fh:
        records = [json.loads(line) for line in fh if line.strip()]
    records.sort(key=lambda r: (r['received_at'], r['vehicle_id']))
    held, polls = {}, []
    for received_at, group in groupby(records, key=lambda r: r['received_at']):
        for record in group:
            held[record['vehicle_id']] = VehiclePosition(**record)
        present = sorted((v for v in held.values() if received_at - v.position_timestamp <= hide_after_s),
                         key=lambda v: v.vehicle_id)
        polls.append((received_at, present))
    return polls


def learned_by_fold(cfg, feed_id, network, polls):
    """{fold: learned medians} from each half of the fleet, in aggregate.trusted's shape."""
    out = {}
    for half in (0, 1):
        learner = Learner(cfg)
        learner.use(feed_id, network)
        buckets = {}
        for _, vehicles in polls:
            for s in learner.observe(feed_id, [v for v in vehicles if fold(v.vehicle_id) == half]):
                key = (s.feed_id, s.route_id, s.direction, s.from_stop, s.to_stop)
                buckets.setdefault(key, {}).setdefault((s.day_type, s.hour), []).append(s.seconds)
        learned = {}
        for key, hours in buckets.items():
            for bucket, seconds in hours.items():
                seconds = seconds[-cfg.learning.samples_per_bucket:]
                median, _, kept, _ = robust(seconds, cfg.learning.outlier_min_samples, cfg.learning.outlier_mads)
                if kept >= cfg.prediction.min_samples:
                    learned.setdefault(key, {})[bucket] = median
        out[half] = learned
    return out


class _Run:
    """One bus along one pattern, from when it was first placed until it leaves it."""
    def __init__(self, shape_id, stop_at, t, along):
        self.shape_id, self.stop_at = shape_id, stop_at
        self.t, self.along = t, along
        self.pending = {}  # stop index -> [(strategy, made_at, predicted_at, basis)]


class Score:
    def __init__(self):
        self.errors = {}  # (strategy, feed, basis, horizon) -> [seconds]
        self.counts = {}  # (strategy, what) -> n

    def count(self, strategy, what):
        self.counts[(strategy, what)] = self.counts.get((strategy, what), 0) + 1

    def add(self, strategy, feed, basis, made_at, predicted_at, passed_at):
        horizon_min = (passed_at - made_at) / 60
        if horizon_min < 0:
            self.count(strategy, 'shown_after_the_bus_had_passed')
            if predicted_at < made_at:
                self.count(strategy, 'of_which_already_due_so_hideable')
            return
        if predicted_at < made_at:
            self.count(strategy, 'still_coming_but_already_due')
        bucket = next((f'{lo}-{hi}' for lo, hi in HORIZONS if lo <= horizon_min < hi), f'{HORIZONS[-1][1]}+')
        self.errors.setdefault((strategy, feed, basis, bucket), []).append(predicted_at - passed_at)

    def unreached(self, run):
        for predictions in run.pending.values():
            for strategy, *_ in predictions:
                self.count(strategy, 'never_reached')


def _stats(errors):
    if not errors:
        return None
    absolute = sorted(abs(e) for e in errors)
    return {
        'n': len(errors),
        'median_abs_s': round(statistics.median(absolute), 1),
        'p90_abs_s': round(absolute[min(len(absolute) - 1, int(0.9 * len(absolute)))], 1),
        'bias_s': round(statistics.fmean(errors), 1),  # + means predicted later than the bus came
        'within_1_min': round(sum(1 for e in absolute if e <= 60) / len(absolute), 3),
        'within_2_min': round(sum(1 for e in absolute if e <= 120) / len(absolute), 3),
    }


def replay_feed(cfg, feed_id, data, polls, score, coverage, window=(float('-inf'), float('inf'))):
    network = Network.read(data, cfg.vehicles.off_route_m)
    catalog = Catalog.read(feed_id, data, network)
    matcher = Matcher(cfg)
    matcher.use(feed_id, network, catalog)
    learned = learned_by_fold(cfg, feed_id, network, polls)
    speed_only = Predictor(cfg)
    by_fold = {}
    for half in (0, 1):
        by_fold[half] = Predictor(cfg)
        by_fold[half].use_learned(learned[1 - half])

    horizon_s = cfg.prediction.max_eta_min * 60
    back_m = cfg.learning.backwards_tolerance_m
    runs = {}

    for t, vehicles in polls:
        for m in matcher.match(feed_id, vehicles):
            coverage[(feed_id, m.matched_by, m.placed)] = coverage.get((feed_id, m.matched_by, m.placed), 0) + 1
            if not m.placed:
                continue
            bus = m.vehicle
            ts = bus.position_timestamp
            run = runs.get(bus.vehicle_id)

            if run is not None and (run.shape_id != m.pattern.shape.id or ts - run.t > cfg.learning.reset_gap_s
                                    or m.along < run.along - back_m):
                score.unreached(run)
                run = None
            if run is None:
                run = runs[bus.vehicle_id] = _Run(m.pattern.shape.id, m.pattern.stop_at, ts, m.along)
                run.feed = feed_id
            elif ts > run.t:
                # Every stop passed since the last report settles its predictions.
                along = max(m.along, run.along)
                span = along - run.along
                for i, at in enumerate(run.stop_at):
                    if at is not None and run.along < at <= along:
                        passed = run.t + (ts - run.t) * ((at - run.along) / span if span > 0 else 0)
                        for strategy, made_at, predicted_at, basis in run.pending.pop(i, []):
                            score.add(strategy, feed_id, basis, made_at, predicted_at, passed)
                run.t, run.along = ts, along

            if not window[0] <= t < window[1]:
                continue  # followed for the truth, not scored
            for strategy, options in STRATEGIES.items():
                predictor = by_fold[fold(bus.vehicle_id)] if options['use_learned'] else speed_only
                for i, predicted_at, basis in predictor.vehicle_arrivals(feed_id, m, t, **options):
                    # Only what a board would show: inside the horizon, and not long overdue.
                    if t - DUE_GRACE_S <= predicted_at <= t + horizon_s:
                        run.pending.setdefault(i, []).append((strategy, t, predicted_at, basis))

    for run in runs.values():
        score.unreached(run)
    return {half: sum(len(v) for v in learned[half].values()) for half in (0, 1)}


def replay(cfg, data_dir, day, feeds=None, from_hour=None, to_hour=None):
    store = TimetableStore(os.path.join(data_dir, 'static'))
    score, coverage, report = Score(), {}, {'day': day, 'feeds': {}}
    midnight = datetime.datetime.fromisoformat(day).replace(
        tzinfo=datetime.timezone(datetime.timedelta(seconds=cfg.timezone_offset_s))).timestamp()
    window = (midnight + from_hour * 3600 if from_hour is not None else float('-inf'),
              midnight + to_hour * 3600 if to_hour is not None else float('inf'))
    if from_hour is not None or to_hour is not None:
        report['scored_hours'] = [from_hour, to_hour]
    for feed in cfg.enabled_feeds:
        if feeds and feed.id not in feeds:
            continue
        path = os.path.join(data_dir, 'raw', feed.id, f'{day}.ndjson.gz')
        data = store.load(feed.id)
        if not os.path.exists(path) or data is None:
            report['feeds'][feed.id] = {'polls': 0, 'note': 'no raw file or no timetable'}
            continue
        polls = read_polls(path, cfg.vehicles.hide_after_s)
        learned = replay_feed(cfg, feed.id, data, polls, score, coverage, window)
        ages = [t - v.position_timestamp for t, vs in polls for v in vs]
        report['feeds'][feed.id] = {
            'polls': len(polls),
            'first_poll_with_buses': min((t for t, vs in polls if vs), default=None),
            'last_poll_with_buses': max((t for t, vs in polls if vs), default=None),
            'most_buses': max((len(vs) for _, vs in polls), default=0),
            'position_age_s': {'median': statistics.median(ages), 'p90': sorted(ages)[int(0.9 * len(ages))]}
            if ages else None,
            'learned_buckets_by_fold': learned,
            'matched': {f'{how}{"" if placed else " (not placed)"}': n
                        for (f, how, placed), n in sorted(coverage.items()) if f == feed.id},
        }

    accuracy = {}
    for strategy in STRATEGIES:
        rows = {k: v for k, v in score.errors.items() if k[0] == strategy}
        all_errors = [e for v in rows.values() for e in v]
        accuracy[strategy] = {
            'overall': _stats(all_errors),
            'by_horizon_min': {b: _stats([e for (s, f, basis, h), v in rows.items() if h == b for e in v])
                               for b in [f'{lo}-{hi}' for lo, hi in HORIZONS]},
            'by_feed': {feed: _stats([e for (s, f, basis, h), v in rows.items() if f == feed for e in v])
                        for feed in sorted({k[1] for k in rows})},
            'by_basis': {basis: _stats([e for (s, f, b, h), v in rows.items() if b == basis for e in v])
                         for basis in sorted({k[2] for k in rows})},
            **{what: score.counts.get((strategy, what), 0)
               for what in ('shown_after_the_bus_had_passed', 'of_which_already_due_so_hideable',
                            'still_coming_but_already_due', 'never_reached')},
        }
    report['accuracy'] = accuracy
    return report


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python -m worker.replay')
    parser.add_argument('day', help='YYYY-MM-DD, local')
    parser.add_argument('--config', default=os.environ.get('WALAOWAY_CONFIG', 'config/walaoway.json'))
    parser.add_argument('--data-dir', default=os.environ.get('WALAOWAY_DATA_DIR', 'data'))
    parser.add_argument('--feed', action='append', help='only this feed (repeatable)')
    parser.add_argument('--out', help='also write the report here')
    parser.add_argument('--from-hour', type=float, help='score predictions made from this local hour')
    parser.add_argument('--to-hour', type=float, help='until this one (26 = 02:00 the next day)')
    args = parser.parse_args(argv)

    report = replay(config_module.load(args.config), args.data_dir, args.day, args.feed,
                    args.from_hour, args.to_hour)
    text = json.dumps(report, indent=2, sort_keys=True)
    if args.out:
        with open(args.out, 'w', encoding='utf-8') as fh:
            fh.write(text + '\n')
    print(text)
    return 0


if __name__ == '__main__':
    sys.exit(main())
