import unittest

from worker import adapters
from worker.config import Feed
from worker.protobuf import DecodeError
from worker.tests import feeds

PENANG = Feed(id='rapid-bus-penang', name='Rapid Penang', adapter='datagovmy_gtfsr', enabled=True,
              realtime_url='https://example.test/rt/', static_url='https://example.test/st/',
              speed_unit='kmh')


def parse(body, feed=PENANG, received_at=1_790_000_100.0):
    return adapters.build(feed).parse(body, received_at)


class DatagovmyTest(unittest.TestCase):
    def test_a_vehicle_comes_out_normalised(self):
        body = feeds.feed(1_790_000_090, feeds.vehicle(
            5.4141, 100.3288, 1_790_000_060, plate='PLV2867', route_id='101',
            trip_id='260923010004S10', speed=36.0, bearing=194.0))

        reading = parse(body)

        self.assertEqual(reading.header_timestamp, 1_790_000_090)
        [bus] = reading.vehicles
        self.assertEqual(bus.source, 'datagovmy_gtfsr')
        self.assertEqual(bus.feed_id, 'rapid-bus-penang')
        self.assertEqual(bus.vehicle_id, 'PLV2867')
        self.assertEqual(bus.plate, 'PLV2867')
        self.assertEqual(bus.route_id, '101')
        self.assertEqual(bus.trip_id, '260923010004S10')
        self.assertIsNone(bus.direction_id)
        self.assertAlmostEqual(bus.lat, 5.4141, places=4)
        self.assertAlmostEqual(bus.lon, 100.3288, places=4)
        self.assertEqual(bus.position_timestamp, 1_790_000_060)
        self.assertEqual(bus.received_at, 1_790_000_100.0)
        self.assertAlmostEqual(bus.bearing, 194.0)

    def test_kmh_speeds_become_metres_per_second(self):
        body = feeds.feed(1, feeds.vehicle(5.4, 100.3, 1, speed=36.0))
        self.assertAlmostEqual(parse(body).vehicles[0].speed_mps, 10.0, places=4)

    def test_a_feed_that_follows_the_spec_is_left_alone(self):
        spec = Feed(**{**PENANG.__dict__, 'speed_unit': 'mps'})
        body = feeds.feed(1, feeds.vehicle(5.4, 100.3, 1, speed=10.0))
        self.assertAlmostEqual(parse(body, feed=spec).vehicles[0].speed_mps, 10.0, places=4)

    def test_missing_optional_fields_stay_missing(self):
        body = feeds.feed(1, feeds.vehicle(5.4, 100.3, 1))
        bus = parse(body).vehicles[0]
        self.assertIsNone(bus.speed_mps)
        self.assertIsNone(bus.bearing)
        self.assertIsNone(bus.route_id)
        self.assertNotIn('speed_mps', bus.record())

    def test_direction_is_read_when_a_feed_sends_it(self):
        body = feeds.feed(1, feeds.vehicle(5.4, 100.3, 1, direction_id=1))
        self.assertEqual(parse(body).vehicles[0].direction_id, 1)

    def test_a_vehicle_with_no_position_is_dropped(self):
        body = feeds.feed(1, feeds.entity_without_position(), feeds.vehicle(5.4, 100.3, 1))
        self.assertEqual(len(parse(body).vehicles), 1)

    def test_no_plate_falls_back_to_route_and_entity(self):
        body = feeds.feed(1, feeds.vehicle(5.4, 100.3, 1, plate=None, route_id='T101', entity_id='7'))
        self.assertEqual(parse(body).vehicles[0].vehicle_id, 'T101#7')

    def test_an_empty_feed_still_has_its_header(self):
        # What Rapid KL sends today: fifteen bytes, a fresh header, no buses.
        body = feeds.feed(1_790_000_090)
        reading = parse(body)
        self.assertEqual(reading.header_timestamp, 1_790_000_090)
        self.assertEqual(reading.vehicles, [])

    def test_truncated_bytes_are_an_error_not_a_quiet_empty(self):
        body = feeds.feed(1, feeds.vehicle(5.4, 100.3, 1))
        with self.assertRaises(DecodeError):
            parse(body[:-3])

    def test_an_unknown_adapter_is_named(self):
        with self.assertRaises(ValueError) as caught:
            adapters.build(Feed(**{**PENANG.__dict__, 'adapter': 'carrier_pigeon'}))
        self.assertIn('carrier_pigeon', str(caught.exception))


if __name__ == '__main__':
    unittest.main()
