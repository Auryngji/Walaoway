import random
import unittest

from worker import health, outcome
from worker.scheduler import DOWNLOAD, RECHECK, REALTIME, REGULAR, STATIC, Scheduler
from worker.tests.support import polling
from worker.tests.test_ratelimit import most_in_any_minute

FEEDS = ['rapid-bus-kl', 'rapid-bus-mrtfeeder', 'rapid-bus-penang']


def run(scheduler, now):
    """Start the next job at its start time. Returns (job, the new now)."""
    job = scheduler.next_job(now)
    now = max(now, job.start)
    assert scheduler.begin(job, now), job
    return job, now


class RhythmTest(unittest.TestCase):
    def test_feeds_start_staggered_across_the_interval(self):
        s = Scheduler(polling(), FEEDS, now=0.0)
        self.assertEqual([s.timing[f].cadence_due for f in FEEDS], [0.0, 20.0, 40.0])

    def test_each_healthy_feed_is_polled_once_a_minute(self):
        s = Scheduler(polling(), FEEDS, now=0.0)
        now, polls = 0.0, {f: [] for f in FEEDS}
        while now < 600:
            job, now = run(s, now)
            polls[job.feed_id].append(now)
            s.realtime_done(job.feed_id, outcome.OK, health.LIVE, now)
        for times in polls.values():
            gaps = [b - a for a, b in zip(times, times[1:])]
            self.assertTrue(all(abs(g - 60) < 1e-6 for g in gaps), gaps)

    def test_a_down_feed_is_asked_every_three_minutes(self):
        s = Scheduler(polling(), ['rapid-bus-kl'], now=0.0)
        job, now = run(s, 0.0)
        s.realtime_done(job.feed_id, outcome.EMPTY, health.DOWN, now)
        self.assertEqual(s.next_job(now).due, 180.0)

    def test_a_feed_coming_back_returns_to_the_minute_rhythm(self):
        s = Scheduler(polling(), ['rapid-bus-kl'], now=0.0)
        job, now = run(s, 0.0)
        s.realtime_done(job.feed_id, outcome.EMPTY, health.DOWN, now)
        job, now = run(s, now)
        self.assertEqual(now, 180.0)
        s.realtime_done(job.feed_id, outcome.OK, health.LIVE, now)
        self.assertEqual(s.next_job(now).due, 240.0)

    def test_off_hours_is_asked_every_three_minutes(self):
        s = Scheduler(polling(), ['rapid-bus-penang'], now=0.0)
        job, now = run(s, 0.0)
        s.realtime_done(job.feed_id, outcome.EMPTY, health.OFF_HOURS, now)
        self.assertEqual(s.next_job(now).due, 180.0)


class FailureTest(unittest.TestCase):
    def test_failures_retry_at_5_10_20_then_wait_for_the_next_regular_poll(self):
        s = Scheduler(polling(), ['rapid-bus-penang'], now=0.0)
        job, now = run(s, 0.0)
        started = []
        for _ in range(4):
            s.realtime_done(job.feed_id, outcome.FAILED, health.DEGRADED, now)
            job, now = run(s, now)
            started.append(now)
        # Asked for +5, +10, +20, but no two requests go out closer than 15s.
        self.assertEqual(started[0], 15.0)   # wanted 5
        self.assertEqual(started[1], 30.0)   # wanted 15 + 10 = 25
        self.assertEqual(started[2], 50.0)   # wanted 30 + 20 = 50
        self.assertEqual(started[3], 65.0)   # retries spent: the regular 60, 15s after 50

    def test_a_down_feed_gets_no_quick_retries(self):
        s = Scheduler(polling(), ['rapid-bus-kl'], now=0.0)
        job, now = run(s, 0.0)
        s.realtime_done(job.feed_id, outcome.FAILED, health.DOWN, now)
        self.assertEqual(s.next_job(now).due, 180.0)

    def test_a_429_holds_every_feed_and_holds_longer_each_time(self):
        s = Scheduler(polling(), FEEDS, now=0.0)
        job, now = run(s, 0.0)
        s.realtime_done(job.feed_id, outcome.THROTTLED, health.DEGRADED, now)
        self.assertEqual(s.next_job(now).start, 60.0)       # 60s hold
        job, now = run(s, now)
        s.realtime_done(job.feed_id, outcome.THROTTLED, health.DEGRADED, now)
        self.assertEqual(s.next_job(now).start, now + 120)  # doubled
        job, now = run(s, now)
        s.realtime_done(job.feed_id, outcome.OK, health.LIVE, now)
        self.assertEqual(s.throttle_streak, 0)

    def test_empty_answers_are_not_retried_quickly(self):
        s = Scheduler(polling(), ['rapid-bus-kl'], now=0.0)
        job, now = run(s, 0.0)
        s.realtime_done(job.feed_id, outcome.EMPTY, health.DEGRADED, now)
        self.assertEqual(s.next_job(now).due, 60.0)


class RecheckTest(unittest.TestCase):
    def test_an_unchanged_feed_is_rechecked_once_when_the_budget_has_room(self):
        s = Scheduler(polling(), ['rapid-bus-penang'], now=0.0)
        job, now = run(s, 0.0)
        s.realtime_done(job.feed_id, outcome.UNCHANGED, health.LIVE, now)
        nxt = s.next_job(now)
        # The recheck wants +8s; the bucket's first token is at +15s, so no room.
        self.assertEqual((nxt.due, nxt.priority), (60.0, REGULAR))

    def test_a_recheck_goes_out_when_a_token_is_free(self):
        s = Scheduler(polling(unchanged_recheck_s=20), ['rapid-bus-penang'], now=0.0)
        job, now = run(s, 0.0)
        s.realtime_done(job.feed_id, outcome.UNCHANGED, health.LIVE, now)
        job, now = run(s, now)
        self.assertEqual((job.due, job.priority), (20.0, RECHECK))
        # Still unchanged: one recheck per stale build, then the rhythm.
        s.realtime_done(job.feed_id, outcome.UNCHANGED, health.LIVE, now)
        self.assertEqual(s.next_job(now).due, 60.0)


class StaticTest(unittest.TestCase):
    def test_a_download_never_jumps_ahead_of_a_poll_due_at_the_same_moment(self):
        s = Scheduler(polling(), ['rapid-bus-penang'], now=0.0, static_due={'rapid-bus-penang': 0.0})
        job = s.next_job(0.0)
        self.assertEqual((job.kind, job.priority), (REALTIME, REGULAR))

    def test_a_download_takes_the_spare_token(self):
        s = Scheduler(polling(), ['rapid-bus-penang'], now=0.0, static_due={'rapid-bus-penang': 0.0})
        job, now = run(s, 0.0)
        s.realtime_done(job.feed_id, outcome.OK, health.LIVE, now)
        job, now = run(s, now)
        self.assertEqual((job.kind, job.priority, now), (STATIC, DOWNLOAD, 15.0))
        s.static_done(job.feed_id, ok=True, now=now, next_refresh_at=86_400.0)
        self.assertEqual(s.timing['rapid-bus-penang'].static_due, 86_400.0)

    def test_a_failed_download_is_tried_again_later(self):
        s = Scheduler(polling(), ['rapid-bus-penang'], now=0.0, static_due={'rapid-bus-penang': 0.0})
        s.static_done('rapid-bus-penang', ok=False, now=15.0, next_refresh_at=86_400.0)
        self.assertEqual(s.timing['rapid-bus-penang'].static_due, 15.0 + 1800)


class BudgetTest(unittest.TestCase):
    def test_an_hour_of_chaos_never_spends_more_than_four_a_minute(self):
        rng = random.Random(11)
        results = [outcome.OK, outcome.EMPTY, outcome.UNCHANGED, outcome.FAILED, outcome.THROTTLED]
        states = [health.LIVE, health.DEGRADED, health.DOWN, health.OFF_HOURS]
        s = Scheduler(polling(unchanged_recheck_s=20), FEEDS, now=0.0,
                      static_due={f: 0.0 for f in FEEDS})
        now, sent = 0.0, []
        while now < 3600:
            job, now = run(s, now)
            sent.append(now)
            if job.kind == STATIC:
                s.static_done(job.feed_id, ok=rng.random() < 0.5, now=now, next_refresh_at=now + 900,
                              throttled=rng.random() < 0.1)
            else:
                s.realtime_done(job.feed_id, rng.choice(results), rng.choice(states), now)
        self.assertLessEqual(most_in_any_minute(sent), 4)


if __name__ == '__main__':
    unittest.main()
