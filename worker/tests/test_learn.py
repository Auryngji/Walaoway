import unittest

from worker.learn import Learner, day_and_hour
from worker.model import VehiclePosition
from worker.network import Network
from worker.tests.support import NOON_MYT, repo_config
from worker.tests.test_network import archive, east

T0 = int(NOON_MYT)  # a Tuesday, 12:00 in Malaysia

STRAIGHT = archive(
    [(0, 0), (east(4000), 0)],
    [('A', 0, 0), ('B', east(1000), 0), ('C', east(2000), 0), ('D', east(3000), 0)])

LOOP = archive(
    [(0, 0), (east(1000), 0), (east(1000), east(1000)), (0, east(1000)), (0, 0)],
    [('HUB', 0, 0), ('B', east(1000), east(500)), ('C', east(500), east(1000)), ('HUB', 0, 0)])


def at(metres, t, north=0.0, trip='T1', plate='WXY1'):
    return VehiclePosition(source='test', feed_id='feed', vehicle_id=plate, lat=north, lon=east(metres),
                           position_timestamp=t, received_at=t, trip_id=trip)


def learner(data=STRAIGHT):
    learning = Learner(repo_config())
    learning.use('feed', Network.read(data, off_route_m=60))
    return learning


def drive(learning, *reports):
    samples = []
    for report in reports:
        samples += learning.observe('feed', [report])
    return samples


class FollowTest(unittest.TestCase):
    def test_a_bus_driving_past_stops_teaches_the_time_between_them(self):
        # 500 m a minute, starting just past A: B at 1:48, C at 3:48, D at 5:48.
        samples = drive(learner(), *[at(100 + 500 * i, T0 + 60 * i) for i in range(7)])
        self.assertEqual([(s.from_stop, s.to_stop) for s in samples], [('B', 'C'), ('C', 'D')])
        for s in samples:
            self.assertAlmostEqual(s.seconds, 120, delta=0.1)
            self.assertAlmostEqual(s.length_m, 1000, delta=1)
            self.assertEqual((s.route_id, s.direction, s.day_type, s.hour), ('101', '0', 'wd', 12))
        self.assertAlmostEqual(samples[0].observed_at, T0 + 108, delta=0.1)

    def test_the_same_report_twice_does_not_break_the_chain(self):
        samples = drive(learner(), at(900, T0), at(1500, T0 + 60), at(1500, T0 + 60), at(2100, T0 + 120))
        self.assertEqual([(s.from_stop, s.to_stop) for s in samples], [('B', 'C')])

    def test_a_few_metres_back_is_standing_still(self):
        samples = drive(learner(), at(900, T0), at(1500, T0 + 60), at(1490, T0 + 120), at(2100, T0 + 180))
        self.assertEqual([(s.from_stop, s.to_stop) for s in samples], [('B', 'C')])

    def test_a_long_silence_starts_the_story_again(self):
        samples = drive(learner(), at(900, T0), at(1100, T0 + 60), at(2100, T0 + 60 + 700))
        self.assertEqual(samples, [])

    def test_a_diversion_teaches_nothing(self):
        samples = drive(learner(), at(900, T0), at(1500, T0 + 60, north=east(200)), at(2100, T0 + 120))
        self.assertEqual(samples, [])

    def test_a_stop_off_the_shape_does_not_break_the_chain(self):
        detour = archive([(0, 0), (east(4000), 0)], [
            ('A', 0, 0), ('B', east(1000), 0), ('FAR', east(1500), east(400)), ('C', east(2000), 0)])
        samples = drive(learner(detour), *[at(100 + 500 * i, T0 + 60 * i) for i in range(5)])
        self.assertEqual([(s.from_stop, s.to_stop) for s in samples], [('B', 'C')])

    def test_a_bus_on_a_trip_the_timetable_does_not_know_is_ignored(self):
        learning = learner()
        self.assertEqual(drive(learning, at(900, T0, trip='X'), at(2100, T0 + 60, trip='X')), [])
        self.assertEqual(learning.trails, {})

    def test_an_impossible_time_is_not_learned(self):
        # 1 km in 20 s is 180 km/h.
        samples = drive(learner(), at(990, T0), at(1010, T0 + 1), at(2010, T0 + 21))
        self.assertEqual(samples, [])

    def test_on_a_loop_the_bus_stays_on_its_leg_and_reaches_the_end(self):
        # Round the 4 km loop at 500 m a minute: B at 1.5 km, C at 2.5 km, HUB at 4 km.
        points = [(0, 0), (1000, 0), (1000, 1000), (0, 1000), (0, 0)]
        cum = [0, 1000, 2000, 3000, 4000]

        def on_loop(d):
            for (x0, y0), (x1, y1), c0, c1 in zip(points, points[1:], cum, cum[1:]):
                if d <= c1:
                    f = (d - c0) / (c1 - c0)
                    return east(x0 + f * (x1 - x0)), east(y0 + f * (y1 - y0))

        reports = []
        # The last report is at the hub, which is also where the line starts:
        # only keeping the bus to its leg places it at 4 km rather than 0.
        for i, d in enumerate([200, 700, 1200, 1700, 2200, 2700, 3200, 3700, 4000]):
            lon, lat = on_loop(d)
            reports.append(VehiclePosition(source='test', feed_id='feed', vehicle_id='L', lat=lat, lon=lon,
                                           position_timestamp=T0 + 60 * i, received_at=T0, trip_id='T1'))
        samples = drive(learner(LOOP), *reports)
        self.assertEqual([(s.from_stop, s.to_stop) for s in samples], [('B', 'C'), ('C', 'HUB')])
        # C at 2.5 km is passed at 4:36; the last 300 m take a whole minute, to 8:00.
        self.assertAlmostEqual(samples[1].seconds, 204, delta=1)


class BucketTest(unittest.TestCase):
    def test_weekends_and_hours_are_local(self):
        self.assertEqual(day_and_hour(NOON_MYT, 8 * 3600), ('wd', 12))
        saturday_1am = NOON_MYT + 3 * 86_400 + 13 * 3600
        self.assertEqual(day_and_hour(saturday_1am, 8 * 3600), ('we', 1))


if __name__ == '__main__':
    unittest.main()
