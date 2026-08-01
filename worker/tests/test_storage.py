import dataclasses
import datetime
import gzip
import os
import tempfile
import unittest

from worker import rawstore
from worker.db import MIGRATIONS, Database, Poll
from worker.learn import Sample
from worker.model import VehiclePosition
from worker.rawstore import RawStore
from worker.tests.support import NOON_MYT

MYT = 8 * 3600
DAY = 86_400


def bus(vehicle_id='PLV1', at=NOON_MYT - 40, lat=5.40):
    return VehiclePosition(source='test', feed_id='rapid-bus-penang', vehicle_id=vehicle_id,
                           lat=lat, lon=100.33, position_timestamp=int(at), received_at=NOON_MYT)


class RawStoreTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.store = RawStore(self.tmp.name, retention_days=60, offset_s=MYT)

    def tearDown(self):
        self.tmp.cleanup()

    def test_only_changed_positions_are_written(self):
        self.assertEqual(self.store.write('penang', [bus(), bus('PLV2')], NOON_MYT), 2)
        self.assertEqual(self.store.write('penang', [bus(), bus('PLV2', lat=5.41)], NOON_MYT + 60), 1)
        self.assertEqual(self.store.write('penang', [bus(), bus('PLV2', lat=5.41)], NOON_MYT + 120), 0)

        records = rawstore.read(self.store.path('penang', datetime.date(2026, 9, 29)))
        self.assertEqual([r['vehicle_id'] for r in records], ['PLV1', 'PLV2', 'PLV2'])
        self.assertEqual(records[2]['lat'], 5.41)
        self.assertNotIn('speed_mps', records[0])  # left out, not null

    def test_a_crash_between_writes_leaves_every_earlier_poll_readable(self):
        self.store.write('penang', [bus()], NOON_MYT)
        path = self.store.path('penang', datetime.date(2026, 9, 29))
        with open(path, 'ab') as fh:
            fh.write(gzip.compress(b'{"vehicle_id":"PLV9"')[:10])  # a write cut short
        with gzip.open(path, 'rt') as fh:
            first = fh.readline()
        self.assertIn('PLV1', first)

    def test_files_are_named_by_the_local_day(self):
        # 23:30 UTC on the 28th is 07:30 on the 29th in Malaysia.
        late = datetime.datetime(2026, 9, 28, 23, 30, tzinfo=datetime.timezone.utc).timestamp()
        self.store.write('penang', [bus(at=late - 30)], late)
        self.assertTrue(os.path.exists(self.store.path('penang', datetime.date(2026, 9, 29))))

    def test_days_past_retention_are_pruned(self):
        for days_ago in (0, 60, 61, 200):
            self.store.last_written.clear()
            self.store.write('penang', [bus(at=NOON_MYT - days_ago * DAY - 40)], NOON_MYT - days_ago * DAY)
        removed = self.store.prune(NOON_MYT)
        self.assertEqual(sorted(os.path.basename(p) for p in removed),
                         ['2026-03-13.ndjson.gz', '2026-07-30.ndjson.gz'])
        self.assertEqual(len(os.listdir(os.path.join(self.tmp.name, 'penang'))), 2)


class DatabaseTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.path = os.path.join(self.tmp.name, 'walaoway.sqlite3')

    def tearDown(self):
        self.tmp.cleanup()

    def test_wal_mode_and_the_schema_version(self):
        db = Database(self.path)
        mode = db.connection.execute('PRAGMA journal_mode').fetchone()[0]
        self.assertEqual(mode, 'wal')
        self.assertEqual(db.version, len(MIGRATIONS))
        db.close()
        # Opening again migrates nothing and loses nothing.
        db = Database(self.path)
        self.assertEqual(db.version, len(MIGRATIONS))
        db.close()

    def test_a_poll_round_trips(self):
        db = Database(self.path)
        self.assertIsNone(db.last_request_at())
        db.log_poll(Poll(polled_at=NOON_MYT, feed='rapid-bus-kl', kind='realtime', outcome='empty',
                         http_status=200, vehicle_count=0, rejected_count=0,
                         header_timestamp=int(NOON_MYT) - 45, latency_ms=310))
        db.log_poll(Poll(polled_at=NOON_MYT + 20, feed='rapid-bus-penang', kind='realtime',
                         outcome='throttled', http_status=429, error='HTTP 429'))
        rows = db.connection.execute('SELECT feed, outcome, http_status, latency_ms FROM feed_polls ORDER BY id').fetchall()
        self.assertEqual(rows, [('rapid-bus-kl', 'empty', 200, 310), ('rapid-bus-penang', 'throttled', 429, None)])
        self.assertEqual(db.last_request_at(), NOON_MYT + 20)
        db.close()


class SampleStoreTest(unittest.TestCase):
    def test_samples_share_one_row_per_segment(self):
        with tempfile.TemporaryDirectory() as directory:
            db = Database(os.path.join(directory, 'walaoway.sqlite3'))
            one = Sample('penang', '101', '0', 'A', 'B', 1000.0, 120.0, NOON_MYT, 'wd', 12)
            db.add_samples([one, dataclasses.replace(one, seconds=130.0)])
            db.add_samples([dataclasses.replace(one, observed_at=None)], migrated=True)
            self.assertEqual(db.connection.execute('SELECT COUNT(*) FROM segments').fetchone()[0], 1)
            rows = db.connection.execute(
                'SELECT seconds, observed_at IS NULL, migrated FROM segment_samples ORDER BY id').fetchall()
            self.assertEqual(rows, [(120.0, 0, 0), (130.0, 0, 0), (120.0, 1, 1)])
            db.close()


if __name__ == '__main__':
    unittest.main()
