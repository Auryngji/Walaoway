import json
import math
import os
import tempfile
import unittest

from worker import replay
from worker.model import VehiclePosition
from worker.rawstore import RawStore
from worker.tests.support import NOON_MYT, repo_config
from worker.tests.test_timetable import gtfs

LAT, LON = 5.40, 100.30
PER_M = 1 / (111_320 * math.cos(math.radians(LAT)))

# A 6 km road in Penang with a stop every kilometre.
ROAD = gtfs(
    routes_txt='route_id,route_short_name,route_long_name\nR1,101,',
    shapes_txt='shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n'
               f'S1,{LAT},{LON},1\nS1,{LAT},{LON + 6000 * PER_M},2',
    trips_txt='trip_id,route_id,direction_id,shape_id,service_id\nT1,R1,0,S1,wd',
    stops_txt='stop_id,stop_name,stop_lat,stop_lon\n' + ''.join(
        f'S{k},Stop {k},{LAT},{LON + 1000 * k * PER_M}\n' for k in range(7)),
    stop_times_txt='trip_id,stop_id,stop_sequence,arrival_time,departure_time\n' + ''.join(
        f'T1,S{k},{k + 1},06:00:00,06:00:00\n' for k in range(7)),
    calendar_txt='service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n'
                 'wd,1,1,1,1,1,1,1,20260101,20261231',
)


def plates(count):
    """Plates falling into both halves of the fleet, so each half has buses to learn from."""
    found, halves = [], {0: 0, 1: 0}
    n = 0
    while len(found) < count:
        plate = f'PLV{n}'
        if halves[replay.fold(plate)] < (count + 1) // 2:
            halves[replay.fold(plate)] += 1
            found.append(plate)
        n += 1
    return found


def day_of_buses(directory, buses=6, speed_mps=500 / 60, data_age_s=0):
    """Buses leaving every 5 minutes, each at a steady speed and saying so, reporting every minute."""
    with open(os.path.join(directory, 'static', 'rapid-bus-penang.zip'), 'wb') as fh:
        fh.write(ROAD)
    store = RawStore(os.path.join(directory, 'raw'), 60, 8 * 3600)
    for minute in range(45):
        now = NOON_MYT + 60 * minute
        reports = []
        for b, plate in enumerate(plates(buses)):
            reported = now - data_age_s
            metres = 50 + speed_mps * (reported - (NOON_MYT + 300 * b))
            if 0 < metres < 5990:
                reports.append(VehiclePosition(
                    source='test', feed_id='rapid-bus-penang', vehicle_id=plate, lat=LAT,
                    lon=LON + metres * PER_M, position_timestamp=int(reported), received_at=now,
                    trip_id='T1', route_id='101', speed_mps=speed_mps))
        store.write('rapid-bus-penang', reports, now)


class ReplayTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        os.makedirs(os.path.join(self.tmp.name, 'static'))
        day_of_buses(self.tmp.name)

    def run_replay(self):
        return replay.replay(repo_config(), self.tmp.name, '2026-09-29', feeds=['rapid-bus-penang'])

    def test_steady_buses_that_report_their_speed_are_predicted_to_the_second(self):
        report = self.run_replay()
        speed = report['accuracy']['reported']
        self.assertGreaterEqual(speed['overall']['n'], 100)
        self.assertLess(speed['overall']['p90_abs_s'], 1)
        self.assertEqual(set(report['feeds']['rapid-bus-penang']['matched']), {'trip'})

    def test_every_prediction_is_scored_or_accounted_for(self):
        speed = self.run_replay()['accuracy']['reported']
        self.assertEqual(speed['shown_after_the_bus_had_passed'], 0)
        self.assertGreater(speed['never_reached'], 0)  # the buses still on the road at the end

    def test_old_positions_show_buses_that_have_already_gone(self):
        # Positions half a minute old: a bus can pass a stop between reporting
        # and being shown, and still be on the board as due.
        with tempfile.TemporaryDirectory() as directory:
            os.makedirs(os.path.join(directory, 'static'))
            day_of_buses(directory, data_age_s=30)
            report = replay.replay(repo_config(), directory, '2026-09-29', feeds=['rapid-bus-penang'])
        self.assertGreater(report['accuracy']['reported']['shown_after_the_bus_had_passed'], 0)

    def test_a_window_scores_only_what_was_predicted_inside_it(self):
        whole = self.run_replay()['accuracy']['reported']['overall']['n']
        part = replay.replay(repo_config(), self.tmp.name, '2026-09-29', feeds=['rapid-bus-penang'],
                             from_hour=12, to_hour=12 + 10 / 60)
        self.assertEqual(part['scored_hours'], [12, 12 + 10 / 60])
        self.assertLess(0, part['accuracy']['reported']['overall']['n'])
        self.assertLess(part['accuracy']['reported']['overall']['n'], whole)

    def test_the_same_files_give_the_same_report(self):
        first = json.dumps(self.run_replay(), sort_keys=True)
        second = json.dumps(self.run_replay(), sort_keys=True)
        self.assertEqual(first, second)

    def test_learning_uses_the_other_half_of_the_fleet(self):
        self.assertEqual({replay.fold(p) for p in plates(6)}, {0, 1})
        report = self.run_replay()
        self.assertTrue(all(n > 0 for n in report['feeds']['rapid-bus-penang']['learned_buckets_by_fold'].values()))
        # Steady buses teach exactly how long each kilometre takes.
        learned = report['accuracy']['learned+reported']['by_basis']['learned']
        self.assertGreater(learned['n'], 50)
        self.assertLess(learned['p90_abs_s'], 2)


if __name__ == '__main__':
    unittest.main()
