import unittest

from worker.catalog import Catalog
from worker.matching import Matcher
from worker.model import VehiclePosition
from worker.network import Network, Shape, bearing_at, measure
from worker.tests.support import NOON_MYT, repo_config
from worker.tests.test_catalog import network_archive
from worker.tests.test_network import east

T0 = int(NOON_MYT)
NORTH = 0.0001  # about 11 m: the far side of the road

# Route 30 runs east on one side of the road and back west on the other.
# Route 40 is a loop: out east, up, back west along the top, down to the hub.
LOOP = [(0, 0), (east(1000), 0), (east(1000), east(1000)), (0, east(1000)), (0, 0)]
ARCHIVE = network_archive(
    routes=['R30,30,', 'R40,40,'],
    trips=['OUT1,R30,0,OUT,', 'BACK1,R30,1,BACK,', 'L1,R40,0,LOOP,'],
    stops=['A,A,0,0', f'B,B,0,{east(2000)}', f'C,C,{NORTH},{east(2000)}', f'D,D,{NORTH},0',
           f'M,M,{east(1000)},{east(1000)}'],
    shapes={'OUT': [(0, 0), (east(2000), 0)], 'BACK': [(east(2000), NORTH), (0, NORTH)], 'LOOP': LOOP},
    stop_times=['OUT1,A,1', 'OUT1,B,2', 'BACK1,C,1', 'BACK1,D,2', 'L1,A,1', 'L1,M,2', 'L1,A,3'],
)


def matcher():
    m = Matcher(repo_config())
    network = Network.read(ARCHIVE, off_route_m=60)
    m.use('feed', network, Catalog.read('feed', ARCHIVE, network))
    return m


def bus(metres_east, t, north=NORTH / 2, trip=None, route='30', bearing=None, speed=None, plate='WXY1'):
    return VehiclePosition(source='test', feed_id='feed', vehicle_id=plate, lat=north, lon=east(metres_east),
                           position_timestamp=t, received_at=t, trip_id=trip, route_id=route,
                           bearing=bearing, speed_mps=speed)


class TripTest(unittest.TestCase):
    def test_a_known_trip_is_placed_on_its_shape(self):
        [m] = matcher().match('feed', [bus(500, T0, north=0, trip='OUT1', speed=9.0)])
        self.assertEqual((m.matched_by, m.route.code, m.direction.id, m.pattern.shape.id), ('trip', '30', '0', 'OUT'))
        self.assertAlmostEqual(m.along, 500, delta=1)
        self.assertEqual(m.speed_mps, 9.0)          # reported, until there is a second report
        self.assertAlmostEqual(m.heading, 90, delta=0.1)

    def test_speed_along_the_line_is_measured_between_reports(self):
        m = matcher()
        m.match('feed', [bus(500, T0, north=0, trip='OUT1', speed=2.0)])
        [second] = m.match('feed', [bus(1000, T0 + 60, north=0, trip='OUT1')])
        self.assertAlmostEqual(second.speed_mps, (2.0 + 500 / 60) / 2, places=3)

    def test_the_trip_average_speed_needs_two_minutes_of_run(self):
        m = matcher()
        [first] = m.match('feed', [bus(100, T0, north=0, trip='OUT1')])
        [one_min] = m.match('feed', [bus(600, T0 + 60, north=0, trip='OUT1')])
        [two_min] = m.match('feed', [bus(1000, T0 + 120, north=0, trip='OUT1')])  # stood a while
        self.assertIsNone(first.trip_speed_mps)
        self.assertIsNone(one_min.trip_speed_mps)
        self.assertAlmostEqual(two_min.trip_speed_mps, 900 / 120, places=2)

    def test_a_bus_far_off_its_shape_is_on_a_diversion(self):
        [m] = matcher().match('feed', [bus(500, T0, north=east(300), trip='OUT1')])
        self.assertFalse(m.placed)
        self.assertEqual(m.route.code, '30')


class RouteTest(unittest.TestCase):
    def test_an_unknown_trip_takes_the_direction_it_is_heading(self):
        [east_] = matcher().match('feed', [bus(500, T0, trip='unknown', bearing=88.0, speed=8.0)])
        [west_] = matcher().match('feed', [bus(500, T0, trip='unknown', bearing=272.0, speed=8.0)])
        self.assertEqual((east_.matched_by, east_.direction.id), ('route', '0'))
        self.assertEqual(west_.direction.id, '1')
        self.assertAlmostEqual(west_.along, 1500, delta=1)

    def test_it_stays_on_the_direction_it_was_moving_along(self):
        m = matcher()
        m.match('feed', [bus(1500, T0, bearing=270.0, speed=8.0)])
        # No bearing now, and a touch nearer the eastbound side: still westbound.
        [later] = m.match('feed', [bus(1000, T0 + 60, north=NORTH * 0.4)])
        self.assertEqual(later.direction.id, '1')

    def test_a_route_the_timetable_lacks_is_left_unplaced(self):
        [m] = matcher().match('feed', [bus(500, T0, route='T110B')])
        self.assertEqual((m.matched_by, m.route), ('none', None))


class LoopTest(unittest.TestCase):
    def test_back_at_the_hub_is_the_end_of_the_trip_not_the_start(self):
        m = matcher()
        track = [(500, 0), (1000, 500), (500, 1000), (0, 500), (0, 0)]  # round the loop
        for i, (x, y) in enumerate(track):
            [last] = m.match('feed', [bus(x, T0 + 60 * i, north=east(y), trip='L1')])
        self.assertAlmostEqual(last.along, 4000, delta=1)


class BearingTest(unittest.TestCase):
    def test_the_lines_bearing(self):
        line = ((0, 0), (east(100), 0), (east(100), 0), (east(100), east(100)))
        shape = Shape('s', line, measure(line))
        self.assertAlmostEqual(bearing_at(shape, 50), 90, delta=0.1)
        self.assertAlmostEqual(bearing_at(shape, 150), 0, delta=0.1)


if __name__ == '__main__':
    unittest.main()
