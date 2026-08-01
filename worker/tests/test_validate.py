import unittest

from worker import validate as v
from worker.model import VehiclePosition
from worker.tests.support import repo_config

PENANG_BOX = (100.14, 5.07, 100.60, 5.69)
NOW = 1_790_000_000


def bus(vehicle_id='PLV1', lat=5.40, lon=100.33, at=NOW - 40, speed=8.0):
    return VehiclePosition(source='test', feed_id='rapid-bus-penang', vehicle_id=vehicle_id,
                           lat=lat, lon=lon, position_timestamp=at, received_at=NOW, speed_mps=speed)


def check(*buses):
    return v.validate(buses, boxes=[PENANG_BOX], now=NOW, vehicles_config=repo_config().vehicles)


class ValidateTest(unittest.TestCase):
    def test_a_good_report_is_kept_as_it_is(self):
        kept, rejected = check(bus())
        self.assertEqual(kept, [bus()])
        self.assertEqual(sum(rejected.values()), 0)

    def test_null_island_and_nan_are_no_fix(self):
        _, rejected = check(bus(lat=0.0, lon=0.0), bus(vehicle_id='B', lat=float('nan')))
        self.assertEqual(rejected[v.NO_FIX], 2)

    def test_outside_the_network_is_dropped_but_the_margin_is_kept(self):
        near = bus(lat=5.80)            # 0.11 deg north of the box: inside the margin
        far = bus(vehicle_id='B', lat=3.1, lon=101.7)  # Kuala Lumpur, in the Penang feed
        kept, rejected = check(near, far)
        self.assertEqual([b.vehicle_id for b in kept], ['PLV1'])
        self.assertEqual(rejected[v.OUT_OF_BOUNDS], 1)

    def test_times_from_the_future_are_dropped_within_a_minute_of_tolerance(self):
        kept, rejected = check(bus(at=NOW + 30), bus(vehicle_id='B', at=NOW + 95_000_000))
        self.assertEqual([b.vehicle_id for b in kept], ['PLV1'])
        self.assertEqual(rejected[v.FUTURE], 1)

    def test_reports_older_than_ten_minutes_are_dropped(self):
        _, rejected = check(bus(at=NOW - 601))
        self.assertEqual(rejected[v.TOO_OLD], 1)

    def test_no_timestamp_is_dropped(self):
        _, rejected = check(bus(at=0))
        self.assertEqual(rejected[v.NO_TIME], 1)

    def test_of_two_reports_for_one_bus_the_newer_wins(self):
        kept, rejected = check(bus(at=NOW - 90, lat=5.41), bus(at=NOW - 30, lat=5.42))
        self.assertEqual(len(kept), 1)
        self.assertAlmostEqual(kept[0].lat, 5.42)
        self.assertEqual(rejected[v.DUPLICATE], 1)

    def test_an_impossible_speed_loses_the_speed_not_the_bus(self):
        kept, _ = check(bus(speed=60.0))  # 216 km/h
        self.assertIsNone(kept[0].speed_mps)
        kept, _ = check(bus(speed=-1.0))
        self.assertIsNone(kept[0].speed_mps)


if __name__ == '__main__':
    unittest.main()
