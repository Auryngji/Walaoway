import unittest

from worker.network import Network, locate, measure, Shape
from worker.tests.test_timetable import gtfs

# About 111 m per 0.001 degree of longitude at the equator.
DEG_PER_M = 1 / 111_320


def east(metres):
    return metres * DEG_PER_M


def shape_rows(shape_id, points):
    return ''.join(f'{shape_id},{lat},{lon},{i}\n' for i, (lon, lat) in enumerate(points, 1))


def archive(points, stops, trips=None, shape_id='S1'):
    """One shape through `points`, one trip calling at `stops` [(id, lon, lat)] in order."""
    trips = trips or [('T1', '101', '0', shape_id)]
    return gtfs(
        shapes_txt='shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n' + shape_rows(shape_id, points),
        trips_txt='trip_id,route_id,direction_id,shape_id,service_id\n'
                  + ''.join(f'{t},{r},{d},{s},wd\n' for t, r, d, s in trips),
        stops_txt='stop_id,stop_lat,stop_lon\n' + ''.join(f'{s},{lat},{lon}\n' for s, lon, lat in stops),
        stop_times_txt='trip_id,stop_id,stop_sequence,arrival_time,departure_time\n'
                       + ''.join(f'{trips[0][0]},{s},{i},06:00:00,06:00:00\n' for i, (s, _, _) in enumerate(stops, 1)),
        calendar_txt='service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n'
                     'wd,1,1,1,1,1,0,0,20260101,20261231',
    )


class GeometryTest(unittest.TestCase):
    def test_a_line_is_measured_in_metres(self):
        self.assertAlmostEqual(measure(((0, 0), (east(1000), 0)))[-1], 1000, delta=1)

    def test_locate_can_be_kept_to_a_stretch_of_the_line(self):
        # Out 2 km and back 2 km on the same road, a few metres apart.
        line = ((0, 0), (east(2000), 0), (east(2000), 0.00005), (0, 0.00005))
        shape = Shape('loop', line, measure(line))
        anywhere = locate(shape, east(500), 0.00002)
        self.assertLess(anywhere.off, 5)
        coming_back = locate(shape, east(500), 0.00002, start=2000)
        self.assertAlmostEqual(coming_back.along, 3500, delta=10)


class PlacementTest(unittest.TestCase):
    def test_stops_on_a_straight_road_are_placed_in_order(self):
        net = Network.read(archive(
            [(0, 0), (east(3000), 0)],
            [('A', 0, 0.0001), ('B', east(1000), 0.0001), ('C', east(3000), -0.0001)]), off_route_m=60)
        pattern = net.pattern_of_trip('T1')
        self.assertEqual(pattern.stop_ids, ('A', 'B', 'C'))
        self.assertEqual([round(a) for a in pattern.stop_at], [0, 1000, 3000])
        self.assertEqual((pattern.route_id, pattern.direction), ('101', '0'))

    def test_a_loop_ends_at_its_end_not_back_at_its_start(self):
        loop = [(0, 0), (east(1000), 0), (east(1000), east(1000)), (0, east(1000)), (0, 0)]
        net = Network.read(archive(loop, [
            ('HUB', 0, 0), ('B', east(1000), east(500)), ('C', east(500), east(1000)), ('HUB', 0, 0)]), off_route_m=60)
        self.assertEqual([round(a) for a in net.pattern_of_trip('T1').stop_at], [0, 1500, 2500, 4000])

    def test_one_stop_beside_a_later_pass_does_not_strand_the_rest(self):
        # T728's case: the first stop is off the start of the line, but close to
        # where the line passes 1.4 km later. Taking that pass would leave
        # every other stop behind it.
        line = [(0, 0), (east(1400), 0), (east(1400), east(200)), (east(1300), east(200)),
                (east(1300), east(-600)), (east(3000), east(-600))]
        net = Network.read(archive(line, [
            ('FIRST', east(1350), east(250)),     # 50 m from the pass at ~1650 m, far from the start
            ('B', east(300), 0), ('C', east(900), 0), ('D', east(2000), east(-600))]), off_route_m=60)
        at = net.pattern_of_trip('T1').stop_at
        self.assertIsNone(at[0])
        # D: 1400 out + 200 up + 100 back + 800 down, then 700 along the last leg.
        self.assertEqual([round(a) for a in at[1:]], [300, 900, 3200])

    def test_a_stop_far_from_the_line_is_left_unplaced(self):
        net = Network.read(archive(
            [(0, 0), (east(2000), 0)],
            [('A', 0, 0), ('FAR', east(1000), east(300)), ('C', east(2000), 0)]), off_route_m=60)
        at = net.pattern_of_trip('T1').stop_at
        self.assertEqual([at[0], at[1], round(at[2])], [0, None, 2000])

    def test_the_first_trip_of_a_shape_gives_its_stops(self):
        net = Network.read(archive(
            [(0, 0), (east(1000), 0)], [('A', 0, 0), ('B', east(1000), 0)],
            trips=[('T1', '101', '0', 'S1'), ('T2', '101', '0', 'S1')]), off_route_m=60)
        self.assertIs(net.pattern_of_trip('T2'), net.pattern_of_trip('T1'))
        self.assertIsNone(net.pattern_of_trip('unknown'))


if __name__ == '__main__':
    unittest.main()
