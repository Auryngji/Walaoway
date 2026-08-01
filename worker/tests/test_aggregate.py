import dataclasses
import os
import tempfile
import unittest

from worker import aggregate
from worker.db import Database, Poll
from worker.learn import Sample
from worker.tests.support import NOON_MYT, repo_config

DAY = 86_400


def sample(seconds, observed_at=NOON_MYT, from_stop='A', hour=12, day_type='wd'):
    return Sample('penang', '101', '0', from_stop, 'B', 1000.0, seconds, observed_at, day_type, hour)


class RobustTest(unittest.TestCase):
    def test_few_samples_are_not_filtered(self):
        self.assertEqual(aggregate.robust([100, 110, 900], 8, 3), (110, 10, 3, 0))

    def test_an_outlier_is_dropped_once_there_are_enough_samples(self):
        median, _, kept, dropped = aggregate.robust([100, 102, 98, 105, 101, 99, 103, 97, 1500], 8, 3)
        self.assertEqual((kept, dropped), (8, 1))
        self.assertEqual(median, 100.5)

    def test_samples_that_agree_exactly_do_not_throw_out_their_neighbours(self):
        # MAD is 0 here; the 10% floor keeps 108 and drops only 400.
        _, _, kept, dropped = aggregate.robust([100] * 8 + [108, 400], 8, 3)
        self.assertEqual((kept, dropped), (9, 1))


class StoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db = Database(os.path.join(self.tmp.name, 'walaoway.sqlite3'))
        self.addCleanup(self.db.close)
        self.learning = repo_config().learning

    def stats(self):
        return self.db.connection.execute(
            'SELECT day_type, hour, median_s, sample_count, dropped_count FROM segment_stats ORDER BY hour').fetchall()

    def test_medians_are_computed_and_only_new_buckets_are_redone(self):
        self.db.add_samples([sample(s) for s in (100, 110, 120)])
        self.assertEqual(aggregate.recompute(self.db, NOON_MYT, self.learning), 1)
        self.assertEqual(self.stats(), [('wd', 12, 110.0, 3, 0)])

        self.db.add_samples([sample(200, hour=13)])
        self.assertEqual(aggregate.recompute(self.db, NOON_MYT, self.learning), 1)  # only hour 13
        self.assertEqual(aggregate.recompute(self.db, NOON_MYT, self.learning), 0)
        self.assertEqual(aggregate.recompute(self.db, NOON_MYT, self.learning, full=True), 2)

    def test_the_median_uses_the_newest_samples_in_the_window(self):
        learning = dataclasses.replace(self.learning, samples_per_bucket=3)
        old = [sample(500, observed_at=NOON_MYT - 200 * DAY)]            # outside the window
        stale = [sample(300, observed_at=NOON_MYT - 10 * DAY - i) for i in range(3)]
        fresh = [sample(100, observed_at=NOON_MYT - i) for i in range(3)]
        self.db.add_samples(old + stale + fresh)
        aggregate.recompute(self.db, NOON_MYT, learning)
        self.assertEqual(self.stats()[0][2], 100.0)

    def test_carried_over_samples_count_only_after_timed_ones(self):
        learning = dataclasses.replace(self.learning, samples_per_bucket=3)
        self.db.add_samples([sample(900, observed_at=None)] * 3, migrated=True)
        aggregate.recompute(self.db, NOON_MYT, learning)
        self.assertEqual(self.stats()[0][2], 900.0)  # all there is
        self.db.add_samples([sample(100, observed_at=NOON_MYT - i) for i in range(3)])
        aggregate.recompute(self.db, NOON_MYT, learning)
        self.assertEqual(self.stats()[0][2], 100.0)  # displaced by real ones

    def test_a_median_over_too_few_samples_is_not_trusted(self):
        self.db.add_samples([sample(100), sample(110)] + [sample(200, from_stop='X')] * 3)
        aggregate.recompute(self.db, NOON_MYT, self.learning)
        learned = aggregate.trusted(self.db, min_samples=3)
        self.assertEqual(learned, {('penang', '101', '0', 'X', 'B'): {('wd', 12): 200.0}})

    def test_pruning_drops_old_samples_and_all_but_the_newest_per_bucket(self):
        learning = dataclasses.replace(self.learning, samples_kept_per_bucket=2, samples_per_bucket=2)
        self.db.add_samples([sample(100, observed_at=NOON_MYT - 181 * DAY)])
        self.db.add_samples([sample(100 + i, observed_at=NOON_MYT - i) for i in range(4)])
        self.db.add_samples([sample(900, observed_at=None)], migrated=True)
        self.assertEqual(aggregate.prune_samples(self.db, NOON_MYT, learning), 4)
        left = self.db.connection.execute('SELECT seconds FROM segment_samples ORDER BY seconds').fetchall()
        self.assertEqual(left, [(100.0,), (101.0,)])


class UptimeTest(unittest.TestCase):
    def test_finished_hours_are_summarised_once(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Database(os.path.join(directory, 'walaoway.sqlite3'))
            hour = NOON_MYT - 3600
            for i, (result, count) in enumerate([('ok', 80), ('ok', 90), ('empty', 0), ('failed', None)]):
                db.log_poll(Poll(hour + 60 * i, 'penang', 'realtime', result, vehicle_count=count))
            db.log_poll(Poll(hour + 300, 'penang', 'static', 'ok'))
            db.log_poll(Poll(NOON_MYT + 10, 'penang', 'realtime', 'ok', vehicle_count=70))  # this hour

            self.assertEqual(aggregate.roll_up_uptime(db, NOON_MYT + 20), 1)
            row = db.connection.execute('SELECT hour_start, polls, ok, empty, failed, vehicles_avg'
                                        ' FROM feed_uptime_hourly').fetchone()
            self.assertEqual(row, (hour, 4, 2, 1, 1, 85.0))
            self.assertEqual(aggregate.roll_up_uptime(db, NOON_MYT + 30), 0)
            db.close()


if __name__ == '__main__':
    unittest.main()
