import dataclasses
import json
import os
import tempfile
import unittest

from worker.config import Region
from worker.predict import Predictor
from worker.publish import Publisher, file_id, write_json
from worker.tests.support import NOON_MYT, repo_config
from worker.tests.test_predict import CATALOG, ROUTE, SCHEDULE, on_line

NOW = NOON_MYT
REGION = Region(id='penang', name='Penang', feeds=('feed',), bounds=(100.1, 5.0, 100.6, 5.7))


def read(path):
    with open(path, encoding='utf-8') as fh:
        return json.load(fh)


class Files(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.config = dataclasses.replace(repo_config(), regions=(REGION,))
        self.publisher = Publisher(self.config, self.tmp.name)

    def path(self, *parts):
        return os.path.join(self.tmp.name, *parts)

    def publish(self, matches, states=None, schedule=None):
        states = states or {'feed': {'state': 'live', 'reason': ''}}
        predictor = Predictor(self.config)
        boards = {('feed', ROUTE.id, d.id): predictor.board('feed', ROUTE, d, [m for m in matches if m.direction is d],
                                                            NOW, schedule, states['feed']['state'])
                  for d in ROUTE.directions}
        self.publisher.regions({'feed': CATALOG}, NOW)
        return self.publisher.region(REGION, {'feed': CATALOG}, {'feed': matches}, boards, states, NOW)


class WriteTest(unittest.TestCase):
    def test_a_file_is_whole_and_nothing_is_left_behind(self):
        with tempfile.TemporaryDirectory() as directory:
            path = os.path.join(directory, 'a', 'b.json')
            write_json(path, {'x': [1, 2]})
            write_json(path, {'x': [3]})
            self.assertEqual(read(path), {'x': [3]})
            self.assertEqual(os.listdir(os.path.dirname(path)), ['b.json'])

    def test_file_ids_are_safe(self):
        self.assertEqual(file_id('unlisted-T110B'), 'unlisted-T110B')
        self.assertEqual(file_id('../etc/x y'), '.._etc_x_y')


class RegionsTest(Files):
    def test_regions_point_at_hashed_geometry_with_poles_and_distances(self):
        self.publisher.regions({'feed': CATALOG}, NOW)
        regions = read(self.path('regions.json'))
        self.assertEqual(regions['attribution'], 'Data: Prasarana via data.gov.my (CC BY 4.0)')
        self.assertEqual(regions['display']['max_eta_min'], 25)
        [route] = regions['regions'][0]['routes']
        self.assertEqual((route['code'], [d['direction_id'] for d in route['directions']]), ('101', ['0', '1']))
        geometry = read(self.path(*route['directions'][0]['geometry'].split('/')))
        self.assertEqual([s['stop_id'] for s in geometry['stops']], ['A', 'B', 'C', 'D'])
        self.assertEqual([s['dist_along_m'] for s in geometry['stops']], [0.0, 1000.0, 2000.0, 3000.0])
        self.assertEqual(len(geometry['line']), 2)

    def test_geometry_no_longer_pointed_at_is_removed_a_generation_later(self):
        self.publisher.regions({'feed': CATALOG}, NOW)
        first = set(os.listdir(self.path('static')))
        self.publisher.regions({}, NOW)          # the timetable went away
        self.assertEqual(set(os.listdir(self.path('static'))), first)  # still pointed at by the last regions.json
        self.publisher.regions({}, NOW)
        self.assertEqual(os.listdir(self.path('static')), [])


class LiveTest(Files):
    def test_a_route_with_a_bus_gets_its_file_and_a_line_in_the_summary(self):
        self.publish([on_line(500, speed=10.0, plate='PLV1')])

        summary = read(self.path('penang', 'summary.json'))
        self.assertEqual(summary['routes'], [{'id': 'R1', 'code': '101', 'feed': 'feed', 'vehicles': 1,
                                              'scheduled': False, 'unlisted': False}])
        route = read(self.path('penang', 'routes', 'R1.json'))
        self.assertEqual(route['feed_state'], 'live')
        east_, west_ = route['directions']
        [bus] = east_['vehicles']
        self.assertEqual((bus['id'], bus['dist_along_m'], bus['data_age_s'], bus['matched_by']),
                         ('PLV1', 500.0, 30, 'trip'))
        self.assertEqual([[e['minutes'] for e in s['eta']] for s in east_['stops']], [[], [0], [2], [4]])
        self.assertEqual(east_['stops'][1]['eta'][0]['basis'], 'speed')
        self.assertEqual(west_['vehicles'], [])

    def test_a_route_with_nothing_to_show_has_no_file(self):
        self.publish([on_line(500, plate='P1')])
        self.publish([])
        self.assertEqual(os.listdir(self.path('penang', 'routes')), [])
        self.assertEqual(read(self.path('penang', 'summary.json'))['routes'], [])

    def test_a_down_feed_publishes_the_timetable(self):
        quarter_to_six = NOW - 6 * 3600 - 15 * 60
        predictor = Predictor(self.config)
        boards = {('feed', 'R1', d.id): predictor.board('feed', ROUTE, d, [], quarter_to_six, SCHEDULE, 'down')
                  for d in ROUTE.directions}
        self.publisher.regions({'feed': CATALOG}, quarter_to_six)
        self.publisher.region(REGION, {'feed': CATALOG}, {'feed': []}, boards,
                              {'feed': {'state': 'down', 'reason': 'empty for 4 polls'}}, quarter_to_six)
        route = read(self.path('penang', 'routes', 'R1.json'))
        west_ = route['directions'][1]
        self.assertEqual(west_['stops'][0]['eta'], [{'vehicle_id': None, 'minutes': 15,
                                                     'type': 'scheduled', 'basis': 'timetable'}])
        self.assertTrue(read(self.path('penang', 'summary.json'))['routes'][0]['scheduled'])

    def test_a_bus_on_a_route_the_timetable_lacks_is_listed_where_it_is(self):
        stray = dataclasses.replace(on_line(500, plate='PLV9'), route=None, direction=None, pattern=None,
                                    along=None, matched_by='none')
        stray = dataclasses.replace(stray, vehicle=dataclasses.replace(stray.vehicle, route_id='T110B'))
        self.publish([stray])
        route = read(self.path('penang', 'routes', 'unlisted-T110B.json'))
        self.assertEqual((route['route']['code'], route['directions']), ('T110B', []))
        self.assertEqual(route['unplaced_vehicles'][0]['id'], 'PLV9')
        self.assertTrue(read(self.path('penang', 'summary.json'))['routes'][0]['unlisted'])

    def test_status_is_the_heartbeat(self):
        self.publisher.status({'feed': {'state': 'down'}}, NOW)
        status = read(self.path('status.json'))
        self.assertEqual((status['generated_at'], status['feeds']['feed']['state']), (round(NOW), 'down'))
        self.assertTrue(status['worker_version'])


if __name__ == '__main__':
    unittest.main()
