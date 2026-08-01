import contextlib
import io
import json
import os
import tempfile
import unittest

from worker import migrate
from worker.db import Database
from worker.tests.support import REPO_CONFIG, repo_config
from worker.tests.test_network import archive, east
from worker.tests.test_timetable import gtfs

# Stops A-D a kilometre apart on a 4 km road. "NOWHERE" has no coordinates,
# so the old recorder skipped it and numbered the stops around it.
ROAD = gtfs(
    shapes_txt='shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n'
               f'S1,0,0,1\nS1,0,{east(4000)},2',
    trips_txt='trip_id,route_id,direction_id,shape_id,service_id\nT1,101,1,S1,wd\nT2,999,0,S1,wd',
    stops_txt='stop_id,stop_lat,stop_lon\n' + ''.join(
        f'{s},0,{east(m)}\n' for s, m in zip('ABCD', (0, 1000, 2000, 3000))) + 'NOWHERE,,\n',
    stop_times_txt='trip_id,stop_id,stop_sequence,arrival_time,departure_time\n'
                   'T1,A,1,06:00:00,06:00:00\nT1,NOWHERE,2,06:01:00,06:01:00\nT1,B,3,06:02:00,06:02:00\n'
                   'T1,C,4,06:04:00,06:04:00\nT1,D,5,06:06:00,06:06:00\n',
    calendar_txt='service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n'
                 'wd,1,1,1,1,1,0,0,20260101,20261231',
)

SAMPLES = {
    'S1|1|wd|8': [110, 120, 130],        # B -> C: carried
    'S1|0|we|9': [100, 110, 5000],       # A -> B: carried, but 5000 s for 1 km is not
    'S1|2|wd|8': [2],                    # C -> D in 2 s: does not fit
    'S1|3|wd|8': [60],                   # past D
    'GONE|0|wd|8': [60, 70],
    'nonsense': [1],
}


class NumberingTest(unittest.TestCase):
    def test_the_recorders_numbering_skips_stops_without_coordinates(self):
        route, direction, stops = migrate.recorder_numbering(ROAD)['S1']
        self.assertEqual((route, direction, stops), ('101', '1', ['A', 'B', 'C', 'D']))


class PlanTest(unittest.TestCase):
    def setUp(self):
        self.carried, self.report = migrate.plan(SAMPLES, {'rapid-bus-penang': ROAD}, repo_config())

    def test_keys_map_to_stop_pairs_with_time_unknown(self):
        pairs = sorted({(s.from_stop, s.to_stop, s.day_type, s.hour) for s in self.carried})
        self.assertEqual(pairs, [('A', 'B', 'we', 9), ('B', 'C', 'wd', 8)])
        self.assertTrue(all(s.observed_at is None for s in self.carried))
        self.assertTrue(all((s.feed_id, s.route_id, s.direction) == ('rapid-bus-penang', '101', '1')
                            for s in self.carried))

    def test_the_report_accounts_for_every_sample(self):
        before = self.report['before']['samples']
        carried = self.report['carried']['samples'] + self.report['carried']['samples_dropped_as_implausible']
        left = sum(self.report['left_behind']['samples'].values())
        self.assertEqual(before, carried + left)
        self.assertEqual(dict(self.report['left_behind']['keys']), {
            'median does not fit the segment it maps to now': 1,
            'segment past the end of the stop list': 1,
            'shape no longer in any timetable': 1,
            'unreadable key': 1,
        })
        self.assertEqual(self.report['carried']['samples_dropped_as_implausible'], 1)


class MediansCheckTest(unittest.TestCase):
    def test_carried_rings_are_checked_against_the_published_medians(self):
        published = {'shapes': {'S1': {'1': {'wd': {'8': 120}}, '0': {'we': {'9': 777}}}}}
        agree, disagree, _ = migrate.compare_medians({'S1|1|wd|8': [110, 120, 130], 'S1|0|we|9': [1, 2, 3]},
                                                     published)
        self.assertEqual((agree, disagree), (1, 1))


class CommandTest(unittest.TestCase):
    def test_a_real_run_stores_archives_and_refuses_to_run_twice(self):
        with tempfile.TemporaryDirectory() as directory:
            timetables = os.path.join(directory, 'static')
            os.makedirs(timetables)
            for feed in repo_config().enabled_feeds:
                with open(os.path.join(timetables, f'{feed.id}.zip'), 'wb') as fh:
                    fh.write(ROAD if feed.id == 'rapid-bus-penang'
                             else archive([(0, 0), (east(10), 0)], [], shape_id=f'{feed.id}-S'))
            samples = os.path.join(directory, 'samples.json')
            with open(samples, 'w') as fh:
                json.dump(SAMPLES, fh)
            data_dir = os.path.join(directory, 'data')
            argv = [samples, '--config', REPO_CONFIG, '--data-dir', data_dir, '--timetables', timetables]

            out = io.StringIO()
            with contextlib.redirect_stdout(out):
                self.assertEqual(migrate.main(argv), 0)
            report = json.loads(out.getvalue())
            self.assertEqual(report['after']['samples'], 5)
            self.assertEqual(sorted(os.listdir(report['archived_to'])), ['report.json', 'samples.json'])

            db = Database(os.path.join(data_dir, 'walaoway.sqlite3'))
            self.assertEqual(db.connection.execute(
                'SELECT COUNT(*) FROM segment_samples WHERE migrated = 1 AND observed_at IS NULL').fetchone()[0], 5)
            db.close()

            with contextlib.redirect_stderr(io.StringIO()):
                self.assertEqual(migrate.main(argv), 1)


if __name__ == '__main__':
    unittest.main()
