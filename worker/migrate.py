"""Carry the old recorder's samples into the worker's database.

    python -m worker.migrate migration/samples.json --segments migration/segments.json [--dry-run]

The recorder filed each time under "shape|segment|wd|hour", where segment n is
the n-th stop of the first trip in trips.txt that uses the shape, to the next.
The worker files by stop pair instead. This rebuilds the recorder's numbering
from the current timetables, exactly as record.py built it, and reads off the
two stop ids.

It is partly lossy, on purpose:

- a shape that is no longer in any timetable cannot be placed, and its samples
  are left behind;
- a shape whose stop list changed since the samples were taken would map them
  onto the wrong stops, so a key whose median no longer fits the length of the
  segment it maps to is left behind too;
- the recorder kept no times, so every sample carried over is marked "time
  unknown" (observed_at NULL, migrated 1). Medians use them only until enough
  timed samples arrive.

The input files are copied to <data dir>/archive/recorder-<time>/ with a report
of what was carried and what was not. Run it with the worker stopped, once;
a second run is refused.
"""

import argparse
import csv
import io
import json
import os
import shutil
import statistics
import sys
import time
import zipfile
from collections import Counter

from worker import aggregate, config as config_module
from worker.db import Database
from worker.learn import Learner, Sample
from worker.network import Network
from worker.timetable import TimetableStore

OLD_MIN_SAMPLES = 3  # record.py's MIN_SAMPLES: fewer than this and it wrote no median
EXAMPLES_KEPT = 5


def recorder_numbering(data):
    """
    {shape_id: (route_id, direction, [stop ids])} as record.py numbered them:
    the first trip per shape in trips.txt order, its stops with coordinates,
    sorted by stop_sequence.
    """
    archive = zipfile.ZipFile(io.BytesIO(data))

    def rows(name):
        with archive.open(name) as fh:
            yield from csv.DictReader(io.TextIOWrapper(fh, 'utf-8-sig'))

    trip_shape, trip_info = {}, {}
    for row in rows('trips.txt'):
        if row.get('shape_id'):
            trip_shape[row['trip_id']] = row['shape_id']
            trip_info[row['trip_id']] = (row['route_id'], row.get('direction_id') or '')
    first = {}
    for trip_id, shape_id in trip_shape.items():
        first.setdefault(shape_id, trip_id)
    wanted = {trip_id: shape_id for shape_id, trip_id in first.items()}

    placed = {row['stop_id'] for row in rows('stops.txt') if row.get('stop_lon') and row.get('stop_lat')}
    calls = {}
    for row in rows('stop_times.txt'):
        if row['trip_id'] in wanted and row['stop_id'] in placed:
            calls.setdefault(wanted[row['trip_id']], []).append((int(float(row.get('stop_sequence') or 0)), row['stop_id']))

    numbering = {}
    for shape_id, trip_id in first.items():
        stops = [stop_id for _, stop_id in sorted(calls.get(shape_id, []), key=lambda call: call[0])]
        numbering[shape_id] = (*trip_info[trip_id], stops)
    return numbering


def plan(samples_json, archives, cfg):
    """
    What would be carried over: (samples to store, report). Writes nothing.

    `archives` is {feed_id: zip bytes}.
    """
    learner = Learner(cfg)

    owners = {}  # shape_id -> [(feed_id, numbering entry, pattern)]
    for feed_id, data in archives.items():
        network = Network.read(data, cfg.vehicles.off_route_m)
        for shape_id, entry in recorder_numbering(data).items():
            owners.setdefault(shape_id, []).append((feed_id, entry, network.patterns.get(shape_id)))

    carried, report = [], {
        'before': {'keys': 0, 'samples': 0, 'shapes': 0},
        'carried': {'keys': 0, 'samples': 0, 'samples_dropped_as_implausible': 0, 'by_feed': Counter()},
        'left_behind': {'keys': Counter(), 'samples': Counter(), 'examples': {}},
    }
    shapes_seen = set()

    def leave(key, ring, reason):
        report['left_behind']['keys'][reason] += 1
        report['left_behind']['samples'][reason] += len(ring)
        report['left_behind']['examples'].setdefault(reason, [])
        if len(report['left_behind']['examples'][reason]) < EXAMPLES_KEPT:
            report['left_behind']['examples'][reason].append(key)

    for key, ring in samples_json.items():
        report['before']['keys'] += 1
        report['before']['samples'] += len(ring)
        parts = key.split('|')
        if len(parts) != 4 or parts[2] not in ('wd', 'we') or not parts[1].isdigit() or not parts[3].isdigit():
            leave(key, ring, 'unreadable key')
            continue
        shape_id, seg, day_type, hour = parts[0], int(parts[1]), parts[2], int(parts[3])
        shapes_seen.add(shape_id)

        found = owners.get(shape_id, [])
        if not found:
            leave(key, ring, 'shape no longer in any timetable')
            continue
        if len(found) > 1:
            leave(key, ring, 'shape in more than one feed')
            continue
        feed_id, (route_id, direction, stops), pattern = found[0]
        if seg + 1 >= len(stops):
            leave(key, ring, 'segment past the end of the stop list')
            continue
        from_stop, to_stop = stops[seg], stops[seg + 1]

        length = _length(pattern, stops, seg)
        seconds = [float(s) for s in ring if isinstance(s, (int, float))]
        if not seconds:
            leave(key, ring, 'no samples')
            continue
        if length is not None and not learner.plausible(statistics.median(seconds), length):
            leave(key, ring, 'median does not fit the segment it maps to now')
            continue
        kept = [s for s in seconds if length is None or learner.plausible(s, length)]
        report['carried']['samples_dropped_as_implausible'] += len(seconds) - len(kept)
        for s in kept:
            carried.append(Sample(feed_id, route_id, direction, from_stop, to_stop, length, s,
                                  None, day_type, hour))
        report['carried']['keys'] += 1
        report['carried']['samples'] += len(kept)
        report['carried']['by_feed'][feed_id] += len(kept)

    report['before']['shapes'] = len(shapes_seen)
    return carried, report


def _length(pattern, stops, seg):
    """
    The segment's length along the shape today, or None if it cannot be measured.

    The recorder left stops without coordinates out of its numbering; the
    worker keeps them, unplaced. So the recorder's list is matched into the
    worker's in order, and the segment measured between the two matches.
    """
    if pattern is None:
        return None
    matched, j = [], 0
    for stop_id in stops:
        while j < len(pattern.stop_ids) and pattern.stop_ids[j] != stop_id:
            j += 1
        if j == len(pattern.stop_ids):
            return None  # the lists disagree beyond missing stops
        matched.append(j)
        j += 1
    start, end = pattern.stop_at[matched[seg]], pattern.stop_at[matched[seg + 1]]
    if start is None or end is None or end <= start:
        return None
    return end - start


def compare_medians(samples_json, segments_json):
    """
    Check the carried samples against the medians the recorder published:
    for every key with enough samples, the median of its ring should be the
    median segments.json holds. Returns (agree, disagree, examples).
    """
    published = {}
    for shape_id, segs in (segments_json.get('shapes') or {}).items():
        for seg, days in segs.items():
            for day_type, hours in days.items():
                for hour, median in hours.items():
                    published[f'{shape_id}|{seg}|{day_type}|{hour}'] = median
    agree, disagree, examples = 0, 0, []
    for key, ring in samples_json.items():
        if len(ring) < OLD_MIN_SAMPLES or key not in published:
            continue
        if round(statistics.median(ring)) == published[key]:
            agree += 1
        else:
            disagree += 1
            if len(examples) < EXAMPLES_KEPT:
                examples.append(key)
    return agree, disagree, examples


def main(argv=None):
    parser = argparse.ArgumentParser(prog='python -m worker.migrate')
    parser.add_argument('samples', help="the recorder's samples.json")
    parser.add_argument('--segments', help="the recorder's segments.json, to check the medians against")
    parser.add_argument('--config', default=os.environ.get('WALAOWAY_CONFIG', 'config/walaoway.json'))
    parser.add_argument('--data-dir', default=os.environ.get('WALAOWAY_DATA_DIR', 'data'))
    parser.add_argument('--timetables', help='folder of <feed>.zip timetables (default: the worker\'s own)')
    parser.add_argument('--dry-run', action='store_true', help='report only; write nothing')
    args = parser.parse_args(argv)

    cfg = config_module.load(args.config)
    store = TimetableStore(args.timetables or os.path.join(args.data_dir, 'static'))
    archives = {feed.id: store.load(feed.id) for feed in cfg.enabled_feeds}
    missing = [feed_id for feed_id, data in archives.items() if data is None]
    if missing:
        print(f'no timetable for {", ".join(missing)} in {store.directory}. Start the worker once so it '
              'downloads them, or point --timetables at a folder of <feed>.zip files.', file=sys.stderr)
        return 1

    with open(args.samples, encoding='utf-8') as fh:
        samples_json = json.load(fh)
    carried, report = plan(samples_json, archives, cfg)

    if args.segments:
        with open(args.segments, encoding='utf-8') as fh:
            agree, disagree, examples = compare_medians(samples_json, json.load(fh))
        report['recorder_medians_check'] = {'agree': agree, 'disagree': disagree, 'examples': examples}

    if not args.dry_run:
        os.makedirs(args.data_dir, exist_ok=True)
        db = Database(os.path.join(args.data_dir, 'walaoway.sqlite3'))
        try:
            done_at = db.get_meta('recorder_migrated_at')
            if done_at:
                print(f'already migrated at {done_at}; refusing to add the samples twice', file=sys.stderr)
                return 1
            db.add_samples(carried, migrated=True)
            now = time.time()
            report['after'] = {
                'segments': db.connection.execute('SELECT COUNT(*) FROM segments').fetchone()[0],
                'samples': db.connection.execute('SELECT COUNT(*) FROM segment_samples WHERE migrated = 1').fetchone()[0],
                'medians': aggregate.recompute(db, now, cfg.learning, full=True),
            }
            report['after']['trusted_medians'] = db.connection.execute(
                'SELECT COUNT(*) FROM segment_stats WHERE sample_count >= ?', (cfg.prediction.min_samples,)).fetchone()[0]
            db.set_meta('recorder_migrated_at', time.strftime('%Y-%m-%dT%H:%M:%S%z'))
        finally:
            db.close()

        archive = os.path.join(args.data_dir, 'archive', time.strftime('recorder-%Y%m%dT%H%M%S'))
        os.makedirs(archive)
        for path in filter(None, (args.samples, args.segments)):
            shutil.copy2(path, archive)
        with open(os.path.join(archive, 'report.json'), 'w', encoding='utf-8') as fh:
            json.dump(report, fh, indent=2)
        report['archived_to'] = archive

    print(json.dumps(report, indent=2))
    return 0


if __name__ == '__main__':
    sys.exit(main())
