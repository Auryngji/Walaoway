"""Nightly copies of the database, an off-site hook, and the way back.

The copy is SQLite's online backup, so it is consistent while the worker keeps
writing. Each is checked with `PRAGMA integrity_check` before it replaces
anything, and named by local date: backups/walaoway-YYYY-MM-DD.sqlite3. The
newest `backups_kept` stay.

Off-site: if WALAOWAY_BACKUP_COMMAND is set, it runs after each backup through
the shell, with WALAOWAY_BACKUP_FILE holding the new file's path. Anything
that copies a file will do, for example

    WALAOWAY_BACKUP_COMMAND='rclone copy "$WALAOWAY_BACKUP_FILE" remote:walaoway'

Where the copies go, and the credentials for it, stay out of the repository.

Restore, with the worker stopped:

    python -m worker.backup restore data/backups/walaoway-2026-09-29.sqlite3

It checks the backup, moves the current database (and its -wal and -shm
files) aside rather than deleting it, and puts the backup in its place.
"""

import argparse
import os
import re
import shutil
import sqlite3
import subprocess
import sys

from worker.timetable import local_date

NAMED = re.compile(r'^walaoway-\d{4}-\d{2}-\d{2}\.sqlite3$')
OFFSITE_TIMEOUT_S = 30 * 60


class BackupError(RuntimeError):
    pass


def check(path):
    """Raise unless `path` is a sound SQLite database."""
    try:
        connection = sqlite3.connect(f'file:{path}?mode=ro', uri=True)
        try:
            result = connection.execute('PRAGMA integrity_check').fetchone()[0]
        finally:
            connection.close()
    except sqlite3.DatabaseError as err:
        raise BackupError(f'{path}: not a readable database ({err})') from err
    if result != 'ok':
        raise BackupError(f'{path}: integrity check failed: {result}')


def copy(source_path, destination):
    """
    A consistent copy of a live database, checked, then moved into place.

    Read through a connection of its own: in WAL mode it sees the last
    committed state and neither waits for the worker's writes nor holds them
    up. The copy is switched out of WAL mode, so it is one self-contained file.
    """
    temporary = destination + '.tmp'
    if os.path.exists(temporary):
        os.remove(temporary)
    source = sqlite3.connect(f'file:{source_path}?mode=ro', uri=True)
    target = sqlite3.connect(temporary)
    try:
        source.backup(target)
        target.execute('PRAGMA journal_mode=DELETE')
    finally:
        target.close()
        source.close()
    check(temporary)
    os.replace(temporary, destination)
    return destination


def nightly(db_path, directory, now, offset_s, keep):
    """Today's backup, and older ones beyond `keep` removed. Returns the new path."""
    os.makedirs(directory, exist_ok=True)
    path = os.path.join(directory, f'walaoway-{local_date(now, offset_s).isoformat()}.sqlite3')
    copy(db_path, path)
    named = sorted(name for name in os.listdir(directory) if NAMED.match(name))
    for name in named[:-keep]:
        os.remove(os.path.join(directory, name))
    return path


def offsite(path, command=None):
    """Run the off-site command for `path`, if one is set. Returns (ran, ok, output)."""
    command = command if command is not None else os.environ.get('WALAOWAY_BACKUP_COMMAND', '')
    if not command.strip():
        return False, True, ''
    try:
        done = subprocess.run(command, shell=True, capture_output=True, text=True, timeout=OFFSITE_TIMEOUT_S,
                              env={**os.environ, 'WALAOWAY_BACKUP_FILE': os.path.abspath(path)})
    except subprocess.TimeoutExpired:
        return True, False, f'timed out after {OFFSITE_TIMEOUT_S}s'
    return True, done.returncode == 0, (done.stdout + done.stderr).strip()


def restore(backup_path, db_path, stamp):
    """
    Put a backup in place of the database. Returns where the old one was moved,
    or None if there was none. Stop the worker first.
    """
    check(backup_path)
    aside = f'{db_path}.before-restore-{stamp}'
    moved = None
    if os.path.exists(db_path):
        os.replace(db_path, aside)
        moved = aside
    # A write-ahead log left beside the restored file would be replayed into
    # it, so it always goes, with or without the database it belonged to.
    for suffix in ('-wal', '-shm'):
        if os.path.exists(db_path + suffix):
            os.replace(db_path + suffix, aside + suffix)
    shutil.copyfile(backup_path, db_path + '.tmp')
    os.replace(db_path + '.tmp', db_path)
    check(db_path)
    return moved


def main(argv=None):
    import time

    parser = argparse.ArgumentParser(prog='python -m worker.backup')
    parser.add_argument('--data-dir', default=os.environ.get('WALAOWAY_DATA_DIR', 'data'))
    actions = parser.add_subparsers(dest='action', required=True)
    actions.add_parser('check', help='check a backup file').add_argument('file')
    actions.add_parser('restore', help='put a backup in place of the database (worker stopped)').add_argument('file')
    args = parser.parse_args(argv)

    try:
        if args.action == 'check':
            check(args.file)
            print(f'{args.file}: ok')
        else:
            db_path = os.path.join(args.data_dir, 'walaoway.sqlite3')
            moved = restore(args.file, db_path, time.strftime('%Y%m%dT%H%M%S'))
            print(f'restored {args.file} to {db_path}')
            if moved:
                print(f'the previous database is at {moved}')
    except BackupError as err:
        print(err, file=sys.stderr)
        return 1
    return 0


if __name__ == '__main__':
    sys.exit(main())
