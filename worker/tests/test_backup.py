import contextlib
import io
import os
import sys
import tempfile
import unittest

from worker import backup
from worker.db import Database, Poll
from worker.tests.support import NOON_MYT

DAY = 86_400
MYT = 8 * 3600


class BackupTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.TemporaryDirectory()
        self.addCleanup(self.tmp.cleanup)
        self.db_path = os.path.join(self.tmp.name, 'walaoway.sqlite3')
        self.db = Database(self.db_path)
        self.addCleanup(lambda: self.db.connection.close())
        self.backups = os.path.join(self.tmp.name, 'backups')

    def polls(self, connection=None):
        connection = connection or self.db.connection
        return connection.execute('SELECT COUNT(*) FROM feed_polls').fetchone()[0]

    def log(self, n):
        for i in range(n):
            self.db.log_poll(Poll(NOON_MYT + i, 'penang', 'realtime', 'ok'))

    def test_a_nightly_backup_is_named_by_local_date_and_old_ones_go(self):
        self.log(3)
        for day in range(4):
            path = backup.nightly(self.db_path, self.backups, NOON_MYT + day * DAY, MYT, keep=2)
        self.assertEqual(sorted(os.listdir(self.backups)),
                         ['walaoway-2026-10-01.sqlite3', 'walaoway-2026-10-02.sqlite3'])
        backup.check(path)

    def test_a_backup_taken_mid_write_is_consistent(self):
        self.log(5)
        self.db.connection.execute('BEGIN')
        self.db.connection.execute("INSERT INTO feed_polls (polled_at, feed, kind, outcome) VALUES (1, 'x', 'realtime', 'ok')")
        path = backup.nightly(self.db_path, self.backups, NOON_MYT, MYT, keep=2)
        self.db.connection.execute('ROLLBACK')
        restored = Database(path)
        self.assertEqual(self.polls(restored.connection), 5)
        restored.close()

    def test_restore_puts_the_backup_back_and_keeps_what_it_replaced(self):
        self.log(5)
        path = backup.nightly(self.db_path, self.backups, NOON_MYT, MYT, keep=2)
        self.log(7)  # work after the backup, then disaster
        self.db.connection.close()
        with open(self.db_path, 'r+b') as fh:
            fh.seek(100)
            fh.write(b'\0' * 4096)

        moved = backup.restore(path, self.db_path, stamp='T1')

        self.assertTrue(moved.endswith('.before-restore-T1'))
        self.assertTrue(os.path.exists(moved))
        self.assertFalse(os.path.exists(self.db_path + '-wal'))
        self.db = Database(self.db_path)
        self.assertEqual(self.polls(), 5)

    def test_a_bad_backup_is_refused_and_touches_nothing(self):
        self.log(2)
        junk = os.path.join(self.tmp.name, 'junk.sqlite3')
        with open(junk, 'wb') as fh:
            fh.write(b'not a database at all' * 100)
        with self.assertRaises(backup.BackupError):
            backup.restore(junk, self.db_path, stamp='T1')
        self.assertEqual(self.polls(), 2)

    def test_the_command_line_checks_a_file(self):
        path = backup.nightly(self.db_path, self.backups, NOON_MYT, MYT, keep=2)
        said = io.StringIO()
        with contextlib.redirect_stdout(said):
            self.assertEqual(backup.main(['check', path]), 0)
        self.assertIn(': ok', said.getvalue())


class OffsiteTest(unittest.TestCase):
    def test_nothing_runs_without_a_command(self):
        self.assertEqual(backup.offsite('x.sqlite3', command=''), (False, True, ''))

    def test_the_command_gets_the_file_path(self):
        with tempfile.TemporaryDirectory() as directory:
            script = os.path.join(directory, 'copy.py')
            said = os.path.join(directory, 'said.txt')
            with open(script, 'w') as fh:
                fh.write('import os, sys\nopen(sys.argv[1], "w").write(os.environ["WALAOWAY_BACKUP_FILE"])\n')
            ran, ok, _ = backup.offsite('b.sqlite3', command=f'"{sys.executable}" "{script}" "{said}"')
            self.assertEqual((ran, ok), (True, True))
            with open(said) as fh:
                self.assertEqual(fh.read(), os.path.abspath('b.sqlite3'))

    def test_a_failing_command_is_reported(self):
        ran, ok, _ = backup.offsite('b.sqlite3', command=f'"{sys.executable}" -c "raise SystemExit(3)"')
        self.assertEqual((ran, ok), (True, False))


if __name__ == '__main__':
    unittest.main()
