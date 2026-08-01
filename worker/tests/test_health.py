import unittest

from worker import health, outcome
from worker.health import FeedHealth
from worker.tests.support import polling

NOW = 1_000_000.0


def fresh():
    return FeedHealth(polling(), hide_after_s=600)


class ClassifyTest(unittest.TestCase):
    def test_the_same_build_is_unchanged_even_with_buses_in_it(self):
        self.assertEqual(outcome.classify(100, 100, 12), outcome.UNCHANGED)

    def test_a_new_empty_build_is_empty(self):
        self.assertEqual(outcome.classify(130, 100, 0), outcome.EMPTY)

    def test_a_new_build_with_buses_is_ok(self):
        self.assertEqual(outcome.classify(130, 100, 12), outcome.OK)

    def test_no_header_is_judged_by_its_buses(self):
        self.assertEqual(outcome.classify(None, None, 0), outcome.EMPTY)
        self.assertEqual(outcome.classify(None, None, 3), outcome.OK)


class StateTest(unittest.TestCase):
    def test_before_the_first_poll(self):
        self.assertEqual(fresh().state(NOW, True)[0], health.DEGRADED)
        self.assertEqual(fresh().state(NOW, False)[0], health.OFF_HOURS)

    def test_fresh_buses_are_live_even_after_hours(self):
        h = fresh()
        h.record(outcome.OK, NOW, header_timestamp=NOW - 20, vehicle_count=80, newest_position=NOW - 40)
        self.assertEqual(h.state(NOW, True), (health.LIVE, ''))
        self.assertEqual(h.state(NOW, False)[0], health.LIVE)
        self.assertEqual((h.vehicle_count, h.last_data_timestamp), (80, NOW - 40))

    def test_four_empty_polls_in_service_hours_is_down(self):
        # Rapid KL on 29 Sep 2026: a fresh header every time, no buses.
        h = fresh()
        for i in range(3):
            h.record(outcome.EMPTY, NOW + 60 * i, header_timestamp=NOW + 60 * i - 30)
            self.assertEqual(h.state(NOW + 60 * i, True)[0], health.DEGRADED)
        h.record(outcome.EMPTY, NOW + 180, header_timestamp=NOW + 150)
        self.assertEqual(h.state(NOW + 180, True)[0], health.DOWN)

    def test_empty_outside_service_hours_is_just_night(self):
        h = fresh()
        for i in range(6):
            h.record(outcome.EMPTY, NOW + 60 * i, header_timestamp=NOW + 60 * i)
        self.assertEqual(h.state(NOW + 300, False)[0], health.OFF_HOURS)

    def test_a_night_of_empty_polls_does_not_greet_the_morning_as_an_outage(self):
        h = fresh()
        for i in range(80):
            h.record(outcome.EMPTY, NOW + 180 * i, header_timestamp=NOW + 180 * i, in_service=False)
        self.assertEqual(h.state(NOW + 80 * 180, False)[0], health.OFF_HOURS)
        morning = NOW + 80 * 180
        h.record(outcome.EMPTY, morning, header_timestamp=morning, in_service=True)
        self.assertEqual(h.state(morning, True)[0], health.DEGRADED)  # the first bus may just be late

    def test_empty_and_unchanged_stays_empty(self):
        h = fresh()
        for i in range(4):
            h.record(outcome.EMPTY, NOW + 60 * i, header_timestamp=NOW + 60 * i)
        h.record(outcome.UNCHANGED, NOW + 250, header_timestamp=NOW + 180)
        self.assertEqual(h.state(NOW + 250, True)[0], health.DOWN)

    def test_failing_is_degraded_at_first_then_down(self):
        h = fresh()
        h.record(outcome.FAILED, NOW, error='HTTP 503')
        state, reason = h.state(NOW + 30, True)
        self.assertEqual(state, health.DEGRADED)
        self.assertIn('HTTP 503', reason)
        h.record(outcome.FAILED, NOW + 120, error='timeout')
        self.assertEqual(h.state(NOW + 180, True)[0], health.DOWN)

    def test_one_good_answer_ends_a_failing_streak(self):
        h = fresh()
        h.record(outcome.FAILED, NOW, error='timeout')
        h.record(outcome.OK, NOW + 200, header_timestamp=NOW + 190, vehicle_count=5)
        self.assertEqual(h.state(NOW + 200, True)[0], health.LIVE)

    def test_a_feed_that_stops_refreshing_degrades_then_goes_down(self):
        h = fresh()
        h.record(outcome.OK, NOW, header_timestamp=NOW, vehicle_count=5)
        h.record(outcome.UNCHANGED, NOW + 200, header_timestamp=NOW)
        self.assertEqual(h.state(NOW + 200, True)[0], health.DEGRADED)
        self.assertEqual(h.state(NOW + 700, True)[0], health.DOWN)

    def test_unchanged_does_not_count_as_another_empty(self):
        h = fresh()
        h.record(outcome.EMPTY, NOW, header_timestamp=NOW)
        for i in range(5):
            h.record(outcome.UNCHANGED, NOW + i, header_timestamp=NOW)
        self.assertEqual(h.consecutive_empties, 1)


if __name__ == '__main__':
    unittest.main()
