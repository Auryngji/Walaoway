import random
import unittest

from worker.ratelimit import TokenBucket


def most_in_any_minute(times):
    times = sorted(times)
    most = 0
    for i, start in enumerate(times):
        most = max(most, sum(1 for t in times[i:] if t < start + 60))
    return most


class TokenBucketTest(unittest.TestCase):
    def test_capacity_one_spaces_requests_fifteen_seconds_apart(self):
        bucket = TokenBucket(4, 1, now=0.0)
        self.assertTrue(bucket.take(0.0))
        self.assertAlmostEqual(bucket.available_at(1.0), 15.0)
        self.assertFalse(bucket.take(14.9))
        self.assertTrue(bucket.take(15.0))

    def test_greedy_asking_never_exceeds_four_in_any_minute(self):
        bucket = TokenBucket(4, 1, now=0.0)
        rng = random.Random(7)
        sent = []
        t = 0.0
        while t < 3600:
            if bucket.take(t):
                sent.append(t)
            t += rng.uniform(0.1, 3.0)
        self.assertLessEqual(most_in_any_minute(sent), 4)
        self.assertGreater(len(sent), 200)  # and it still uses the budget

    def test_a_restart_does_not_hand_out_a_fresh_token(self):
        bucket = TokenBucket(4, 1, now=100.0, last_request_at=95.0)
        self.assertFalse(bucket.take(100.0))
        self.assertAlmostEqual(bucket.available_at(100.0), 110.0)

    def test_a_hold_stops_everything_until_it_ends(self):
        bucket = TokenBucket(4, 1, now=0.0)
        bucket.hold(90.0)
        self.assertFalse(bucket.take(60.0))
        self.assertEqual(bucket.available_at(60.0), 90.0)
        self.assertTrue(bucket.take(90.0))


if __name__ == '__main__':
    unittest.main()
