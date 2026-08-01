import unittest

from worker.catalog import Catalog
from worker.matching import Match
from worker.model import VehiclePosition
from worker.network import Network
from worker.predict import (FALLBACK, HEADWAY, LEARNED, LIVE, SCHEDULED, SPEED, TIMETABLE, Predictor)
from worker.schedule import Schedule
from worker.tests.support import NOON_MYT, repo_config
from worker.tests.test_catalog import network_archive
from worker.tests.test_network import east
from worker.timetable import Timetable

NOW = NOON_MYT  # Tuesday 12:00 in Malaysia

ARCHIVE = network_archive(
    routes=['R1,101,'],
    trips=['T1,R1,0,S1,', 'T2,R1,1,S2,'],
    stops=['A,A,0,0', f'B,B,0,{east(1000)}', f'C,C,0,{east(2000)}', f'D,D,0,{east(3000)}'],
    shapes={'S1': [(0, 0), (east(4000), 0)], 'S2': [(east(4000), 0.0001), (0, 0.0001)]},
    stop_times=['T1,A,1', 'T1,B,2', 'T1,C,3', 'T1,D,4', 'T2,D,1', 'T2,A,2'],
)
NETWORK = Network.read(ARCHIVE, off_route_m=60)
CATALOG = Catalog.read('feed', ARCHIVE, NETWORK)
ROUTE = CATALOG.routes['R1']
EAST, WEST = ROUTE.directions
SCHEDULE = Schedule.read(ARCHIVE, Timetable.read(ARCHIVE), 8 * 3600)


def on_line(metres, reported=NOW - 30, speed=None, plate='WXY1', direction=EAST):
    bus = VehiclePosition(source='test', feed_id='feed', vehicle_id=plate, lat=0, lon=east(metres),
                          position_timestamp=int(reported), received_at=NOW, speed_mps=speed)
    return Match(bus, ROUTE, direction, direction.pattern, float(metres), speed, 90.0, 'trip')


def predictor(learned=None):
    p = Predictor(repo_config())
    p.use_learned(learned or {})
    return p


def seg(a, b, seconds, hour=12, day='wd'):
    return {('feed', 'R1', '0', a, b): {(day, hour): seconds}}


class OneBusTest(unittest.TestCase):
    def test_speed_counts_from_when_the_bus_reported(self):
        arrivals = predictor().vehicle_arrivals('feed', on_line(500, speed=10.0), NOW)
        self.assertEqual([(i, round(at - NOW), basis) for i, at, basis in arrivals],
                         [(1, 20, SPEED), (2, 120, SPEED), (3, 220, SPEED)])

    def test_the_speed_measured_along_the_line_can_stand_in_for_the_reported_one(self):
        m = on_line(500, speed=10.0)
        m = Match(m.vehicle, m.route, m.direction, m.pattern, m.along, 5.0, m.heading, m.matched_by)
        [(_, at, basis), *_] = predictor().vehicle_arrivals('feed', m, NOW, speed_source='measured')
        self.assertEqual((basis, round(at - (NOW - 30))), (SPEED, 100))

    def test_blend_and_flat(self):
        m = on_line(500, speed=10.0)
        steady = Match(m.vehicle, m.route, m.direction, m.pattern, m.along, 10.0, m.heading, m.matched_by, 6.0)
        fallback = 19 / 3.6
        [(_, at, basis), *_] = predictor().vehicle_arrivals('feed', steady, NOW, speed_source='blend')
        self.assertEqual(basis, SPEED)
        self.assertAlmostEqual(at - (NOW - 30), 500 / ((6.0 + fallback) / 2), places=3)
        [(_, at, basis), *_] = predictor().vehicle_arrivals('feed', m, NOW, speed_source='blend')
        self.assertEqual(basis, FALLBACK)  # no trip average yet
        [(_, at, basis), *_] = predictor().vehicle_arrivals('feed', steady, NOW, speed_source='flat')
        self.assertEqual((basis, round(at - (NOW - 30))), (FALLBACK, round(500 / fallback)))

    def test_a_standing_bus_uses_the_city_average(self):
        [(_, at, basis), *_] = predictor().vehicle_arrivals('feed', on_line(500, speed=0.5), NOW)
        self.assertEqual(basis, FALLBACK)
        self.assertAlmostEqual(at - (NOW - 30), 500 / (19 / 3.6), places=3)

    def test_learned_times_take_over_and_the_first_stretch_takes_its_share(self):
        learned = {**seg('A', 'B', 200), **seg('B', 'C', 120), **seg('C', 'D', 90)}
        arrivals = predictor(learned).vehicle_arrivals('feed', on_line(500, speed=10.0), NOW)
        self.assertEqual([(i, round(at - (NOW - 30)), basis) for i, at, basis in arrivals],
                         [(1, 100, LEARNED), (2, 220, LEARNED), (3, 310, LEARNED)])

    def test_an_arrival_is_only_as_learned_as_the_weakest_stretch_before_it(self):
        learned = seg('B', 'C', 120)
        arrivals = predictor(learned).vehicle_arrivals('feed', on_line(500, speed=10.0), NOW)
        self.assertEqual([basis for _, _, basis in arrivals], [SPEED, SPEED, SPEED])
        self.assertAlmostEqual(arrivals[1][1] - arrivals[0][1], 120)

    def test_the_hour_either_side_stands_in(self):
        learned = seg('A', 'B', 200, hour=11)
        [(_, at, basis), *_] = predictor(learned).vehicle_arrivals('feed', on_line(500), NOW)
        self.assertEqual((basis, round(at - (NOW - 30))), (LEARNED, 100))

    def test_nothing_past_the_horizon(self):
        crawling = on_line(0.5, speed=1.2)  # 4.3 km/h: about 14 minutes a kilometre
        self.assertEqual([i for i, _, _ in predictor().vehicle_arrivals('feed', crawling, NOW)], [1])


class BoardTest(unittest.TestCase):
    def test_each_stop_shows_the_soonest_buses_that_have_not_passed_it(self):
        buses = [on_line(500, speed=10.0, plate='P1'), on_line(1500, speed=10.0, plate='P2'),
                 on_line(200, speed=10.0, plate='P3')]
        board = predictor().board('feed', ROUTE, EAST, buses, NOW)
        self.assertEqual([[a.vehicle_id for a in stop] for stop in board],
                         [[], ['P1', 'P3'], ['P2', 'P1'], ['P2', 'P1']])
        self.assertTrue(all(a.type == LIVE for stop in board for a in stop))

    def test_small_wobbles_are_smoothed_and_big_changes_pass(self):
        p = predictor()
        first = p.board('feed', ROUTE, EAST, [on_line(500, speed=10.0)], NOW)[1][0].at
        wobble = p.board('feed', ROUTE, EAST, [on_line(500, speed=8.0)], NOW)[1][0].at     # 500 m: +12.5 s raw
        self.assertAlmostEqual(wobble - first, 6.25, delta=0.01)
        jump = p.board('feed', ROUTE, EAST, [on_line(500, speed=2.0)], NOW)[1][0].at       # +200 s raw
        self.assertAlmostEqual(jump - first, 200, delta=0.1)

    def test_a_down_feed_falls_back_to_the_timetable(self):
        quarter_to_six = NOW - 6 * 3600 - 15 * 60
        board = predictor().board('feed', ROUTE, WEST, [], quarter_to_six, SCHEDULE, 'down')
        self.assertEqual([[(a.type, a.basis, a.at - quarter_to_six) for a in stop] for stop in board],
                         [[(SCHEDULED, TIMETABLE, 900)], [(SCHEDULED, TIMETABLE, 900)]])  # the 06:00

    def test_a_live_feed_does_not(self):
        self.assertEqual(predictor().board('feed', ROUTE, WEST, [], NOW, SCHEDULE, 'live'), [[], []])

    def test_a_frequency_timetable_gives_a_headway(self):
        frequent = network_archive(
            routes=['R1,101,'], trips=['T1,R1,0,S1,'],
            stops=['A,A,0,0', f'B,B,0,{east(1000)}'], shapes={'S1': [(0, 0), (east(2000), 0)]},
            stop_times=['T1,A,1', 'T1,B,2'])
        frequent_schedule = Schedule.read(frequent, Timetable.read(frequent), 8 * 3600)
        frequent_schedule.windows[('R1', '0')] = [('wd', 6 * 3600, 22 * 3600, 1800)]
        board = predictor().board('feed', ROUTE, EAST, [], NOW, frequent_schedule, 'down')
        self.assertEqual({(a.type, a.basis, a.headway_s) for stop in board for a in stop},
                         {(SCHEDULED, HEADWAY, 1800)})


if __name__ == '__main__':
    unittest.main()
