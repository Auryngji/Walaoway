import unittest

from worker.catalog import Catalog, code_order, without_direction
from worker.network import Network
from worker.tests.test_network import east, shape_rows
from worker.tests.test_timetable import gtfs


def network_archive(routes, trips, stops, shapes, stop_times):
    return gtfs(
        routes_txt='route_id,route_short_name,route_long_name\n' + ''.join(f'{r}\n' for r in routes),
        trips_txt='trip_id,route_id,direction_id,shape_id,trip_headsign,service_id\n' + ''.join(f'{t},wd\n' for t in trips),
        stops_txt='stop_id,stop_name,stop_lat,stop_lon\n' + ''.join(f'{s}\n' for s in stops),
        shapes_txt='shape_id,shape_pt_lat,shape_pt_lon,shape_pt_sequence\n' + ''.join(shape_rows(k, v) for k, v in shapes.items()),
        stop_times_txt='trip_id,stop_id,stop_sequence,arrival_time,departure_time\n' + ''.join(f'{s},06:00:00,06:00:00\n' for s in stop_times),
        calendar_txt='service_id,monday,tuesday,wednesday,thursday,friday,saturday,sunday,start_date,end_date\n'
                     'wd,1,1,1,1,1,0,0,20260101,20261231',
    )


OUT, BACK = [(0, 0), (east(2000), 0)], [(east(2000), 0.0001), (0, 0.0001)]

ARCHIVE = network_archive(
    routes=['R1,751,Taman Sri Muda ~ Hab Pasar Seni via Klang', 'R2,,T114', 'R3,401,401'],
    trips=['A1,R1,0,OUT,', 'A2,R1,1,BACK,', 'A3,R1,1,BACK2,', 'A4,R1,1,BACK,',
           'B1,R2,0,OUT,', 'C1,R3,0,OUT,Weld Quay - Balik Pulau'],
    stops=['S1,TAMAN SRI MUDA,0,0', f'S2,HAB PASAR SENI,0,{east(2000)}',
           f'S3,PASAR SENI (UTARA),0.0001,{east(2000)}', 'S4,SRI MUDA SELATAN,0.0001,0'],
    shapes={'OUT': OUT, 'BACK': BACK, 'BACK2': BACK[:1] + [(east(1000), 0.0001)]},
    stop_times=['A1,S1,1', 'A1,S2,2', 'A2,S3,1', 'A2,S4,2', 'A3,S3,1', 'B1,S1,1', 'B1,S2,2', 'C1,S1,1', 'C1,S2,2'],
)


def catalog():
    return Catalog.read('feed', ARCHIVE, Network.read(ARCHIVE, off_route_m=60))


class RouteTest(unittest.TestCase):
    def test_the_code_is_the_short_name_or_else_the_long_one(self):
        routes = catalog().routes
        self.assertEqual((routes['R1'].code, routes['R1'].name),
                         ('751', 'Taman Sri Muda ~ Hab Pasar Seni via Klang'))
        self.assertEqual((routes['R2'].code, routes['R2'].name), ('T114', ''))
        self.assertEqual((routes['R3'].code, routes['R3'].name), ('401', ''))  # same text twice

    def test_live_codes_match_by_id_code_or_with_a_direction_suffix(self):
        cat = catalog()
        self.assertEqual(cat.match('t114').id, 'R2')
        self.assertEqual(cat.match('R3').id, 'R3')
        self.assertEqual(cat.match('751 INBOUND').id, 'R1')
        self.assertIsNone(cat.match('T110B'))
        self.assertIsNone(cat.match(''))

    def test_a_direction_is_the_shape_most_of_its_trips_use(self):
        back = catalog().routes['R1'].directions[1]
        self.assertEqual(back.pattern.shape.id, 'BACK')


class EndsTest(unittest.TestCase):
    def test_the_long_name_ends_follow_each_directions_stops(self):
        out, back = catalog().routes['R1'].directions
        self.assertEqual((out.origin, out.destination, out.via), ('Taman Sri Muda', 'Hab Pasar Seni', 'via Klang'))
        self.assertEqual((back.origin, back.destination), ('Hab Pasar Seni', 'Taman Sri Muda'))

    def test_without_two_ends_in_the_name_the_stops_say(self):
        [out] = catalog().routes['R2'].directions
        self.assertEqual((out.origin, out.destination), ('TAMAN SRI MUDA', 'HAB PASAR SENI'))

    def test_the_headsign_is_kept(self):
        [out] = catalog().routes['R3'].directions
        self.assertEqual(out.headsign, 'Weld Quay - Balik Pulau')


class HelpersTest(unittest.TestCase):
    def test_codes_sort_the_way_people_read_them(self):
        codes = ['100', '12', 'T114', 'T20', '401', 'P102']
        self.assertEqual(sorted(codes, key=code_order), ['12', '100', '401', 'P102', 'T20', 'T114'])

    def test_direction_suffixes_come_off(self):
        self.assertEqual(without_direction('T155 Inbound'), 'T155')
        self.assertEqual(without_direction('T155-OUT'), 'T155')


if __name__ == '__main__':
    unittest.main()
