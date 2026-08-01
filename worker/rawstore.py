"""Every position a bus reported, kept for a while.

One file per feed per local day: raw/{feed}/{YYYY-MM-DD}.ndjson.gz, one JSON
object per line. It is what a replay test feeds back through the pipeline and
what a better travel-time model would be trained on later.

A position is only written when it differs from what was last written for that
bus. Buses report about once a minute and the feed is polled about as often,
so most polls repeat the last report, and repeating it would triple the files
while adding nothing.

Each write appends a complete gzip member and closes the file. A crash loses
at most the poll in hand; `gzip` reads the members back as one stream.
"""

import datetime
import gzip
import json
import os
import re

from worker.timetable import local_date

DATED = re.compile(r'^(\d{4}-\d{2}-\d{2})\.ndjson\.gz$')


class RawStore:
    def __init__(self, directory, retention_days, offset_s):
        self.directory = directory
        self.retention_days = retention_days
        self.offset_s = offset_s
        self.last_written = {}  # (feed, vehicle) -> (timestamp, lat, lon)

    def path(self, feed_id, date):
        return os.path.join(self.directory, feed_id, f'{date.isoformat()}.ndjson.gz')

    def write(self, feed_id, vehicles, now):
        """Append the positions that changed. Returns how many were written."""
        lines = []
        for bus in vehicles:
            key = (feed_id, bus.vehicle_id)
            said = (bus.position_timestamp, bus.lat, bus.lon)
            if self.last_written.get(key) == said:
                continue
            self.last_written[key] = said
            lines.append(json.dumps(bus.record(), separators=(',', ':')))

        if not lines:
            return 0

        path = self.path(feed_id, local_date(now, self.offset_s))
        os.makedirs(os.path.dirname(path), exist_ok=True)
        with gzip.open(path, 'ab') as fh:
            fh.write(('\n'.join(lines) + '\n').encode('utf-8'))
        return len(lines)

    def prune(self, now):
        """Delete days older than the retention period. Returns the paths removed."""
        cutoff = local_date(now, self.offset_s) - datetime.timedelta(days=self.retention_days)
        removed = []
        if not os.path.isdir(self.directory):
            return removed
        for feed_id in os.listdir(self.directory):
            folder = os.path.join(self.directory, feed_id)
            if not os.path.isdir(folder):
                continue
            for name in os.listdir(folder):
                match = DATED.match(name)
                if match and datetime.date.fromisoformat(match.group(1)) < cutoff:
                    os.remove(os.path.join(folder, name))
                    removed.append(os.path.join(folder, name))
        return removed


def read(path):
    """Every record in one day's file."""
    with gzip.open(path, 'rt', encoding='utf-8') as fh:
        return [json.loads(line) for line in fh if line.strip()]
