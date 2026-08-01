"""The worker's SQLite database: what it has learned and how the feeds behaved.

WAL mode, so the publisher and a backup can read while polls are written.
Tables arrive through numbered migrations, recorded in `user_version`, so a
server that has been running for months upgrades in place.
"""

import sqlite3
from dataclasses import astuple, dataclass

MIGRATIONS = [
    # 1: every request this worker sent upstream, and what came back.
    """
    CREATE TABLE feed_polls (
        id INTEGER PRIMARY KEY,
        polled_at REAL NOT NULL,        -- epoch seconds, when the request went out
        feed TEXT NOT NULL,
        kind TEXT NOT NULL,             -- realtime | static
        outcome TEXT NOT NULL,          -- ok | empty | unchanged | failed | throttled
        http_status INTEGER,
        vehicle_count INTEGER,          -- positions kept after validation
        rejected_count INTEGER,         -- positions dropped by validation
        header_timestamp INTEGER,       -- when the feed says it was built
        latency_ms INTEGER,
        error TEXT
    );
    CREATE INDEX feed_polls_by_feed_time ON feed_polls (feed, polled_at);
    """,

    # 2: what the buses have taught us about travel times, and feed uptime.
    """
    CREATE TABLE segments (
        id INTEGER PRIMARY KEY,
        feed TEXT NOT NULL,
        route_id TEXT NOT NULL,
        direction TEXT NOT NULL,        -- the timetable's direction_id, or ''
        from_stop TEXT NOT NULL,
        to_stop TEXT NOT NULL,
        length_m REAL,                  -- along the shape, as last measured
        UNIQUE (feed, route_id, direction, from_stop, to_stop)
    );

    CREATE TABLE segment_samples (
        id INTEGER PRIMARY KEY,
        segment_id INTEGER NOT NULL REFERENCES segments (id),
        day_type TEXT NOT NULL,         -- wd | we, local
        hour INTEGER NOT NULL,          -- 0-23, local, when the bus passed from_stop
        seconds REAL NOT NULL,
        observed_at REAL,               -- when the bus passed from_stop; NULL = time unknown
        migrated INTEGER NOT NULL DEFAULT 0  -- 1 = carried over from the old recorder
    );
    CREATE INDEX segment_samples_by_bucket ON segment_samples (segment_id, day_type, hour, observed_at);

    CREATE TABLE segment_stats (
        segment_id INTEGER NOT NULL REFERENCES segments (id),
        day_type TEXT NOT NULL,
        hour INTEGER NOT NULL,
        median_s REAL NOT NULL,
        mad_s REAL NOT NULL,            -- median absolute deviation of the samples used
        sample_count INTEGER NOT NULL,  -- samples the median is taken over
        dropped_count INTEGER NOT NULL, -- outliers left out
        computed_at REAL NOT NULL,
        PRIMARY KEY (segment_id, day_type, hour)
    ) WITHOUT ROWID;

    CREATE TABLE feed_uptime_hourly (
        feed TEXT NOT NULL,
        hour_start REAL NOT NULL,       -- epoch seconds at the top of the hour
        polls INTEGER NOT NULL,
        ok INTEGER NOT NULL,
        empty INTEGER NOT NULL,
        unchanged INTEGER NOT NULL,
        failed INTEGER NOT NULL,
        throttled INTEGER NOT NULL,
        vehicles_avg REAL,              -- over the polls that came back ok
        PRIMARY KEY (feed, hour_start)
    ) WITHOUT ROWID;

    CREATE TABLE meta (
        key TEXT PRIMARY KEY,
        value TEXT
    ) WITHOUT ROWID;
    """,
]


@dataclass
class Poll:
    polled_at: float
    feed: str
    kind: str
    outcome: str
    http_status: int | None = None
    vehicle_count: int | None = None
    rejected_count: int | None = None
    header_timestamp: int | None = None
    latency_ms: int | None = None
    error: str | None = None


class Database:
    def __init__(self, path):
        self.path = path
        self.segment_ids = {}
        self.connection = sqlite3.connect(path)
        self.connection.execute('PRAGMA journal_mode=WAL')
        self.connection.execute('PRAGMA synchronous=NORMAL')
        self.connection.execute('PRAGMA foreign_keys=ON')
        self._migrate()

    def _migrate(self):
        version = self.connection.execute('PRAGMA user_version').fetchone()[0]
        for number, script in enumerate(MIGRATIONS[version:], start=version + 1):
            # One transaction per migration, version included: SQLite's schema
            # changes are transactional, so a failure leaves the last version.
            self.connection.executescript(f'BEGIN; {script} PRAGMA user_version = {number}; COMMIT;')

    @property
    def version(self):
        return self.connection.execute('PRAGMA user_version').fetchone()[0]

    def log_poll(self, poll):
        with self.connection:
            self.connection.execute(
                'INSERT INTO feed_polls (polled_at, feed, kind, outcome, http_status, vehicle_count,'
                ' rejected_count, header_timestamp, latency_ms, error)'
                ' VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)',
                astuple(poll),
            )

    def segment_id(self, feed, route_id, direction, from_stop, to_stop, length_m=None):
        """The id of one segment, created the first time it is seen."""
        key = (feed, route_id, direction, from_stop, to_stop)
        known = self.segment_ids.get(key)
        if known is not None:
            return known
        self.connection.execute(
            'INSERT INTO segments (feed, route_id, direction, from_stop, to_stop, length_m)'
            ' VALUES (?, ?, ?, ?, ?, ?)'
            ' ON CONFLICT (feed, route_id, direction, from_stop, to_stop)'
            ' DO UPDATE SET length_m = COALESCE(excluded.length_m, length_m)',
            (*key, length_m))
        row = self.connection.execute(
            'SELECT id FROM segments WHERE feed = ? AND route_id = ? AND direction = ?'
            ' AND from_stop = ? AND to_stop = ?', key).fetchone()
        self.segment_ids[key] = row[0]
        return row[0]

    def add_samples(self, samples, migrated=False):
        """Store learn.Sample records. Returns how many."""
        if not samples:
            return 0
        with self.connection:
            rows = [
                (self.segment_id(s.feed_id, s.route_id, s.direction, s.from_stop, s.to_stop, s.length_m),
                 s.day_type, s.hour, s.seconds, s.observed_at, int(migrated))
                for s in samples
            ]
            self.connection.executemany(
                'INSERT INTO segment_samples (segment_id, day_type, hour, seconds, observed_at, migrated)'
                ' VALUES (?, ?, ?, ?, ?, ?)', rows)
        return len(rows)

    def get_meta(self, key, default=None):
        row = self.connection.execute('SELECT value FROM meta WHERE key = ?', (key,)).fetchone()
        return row[0] if row else default

    def set_meta(self, key, value):
        with self.connection:
            self.connection.execute(
                'INSERT INTO meta (key, value) VALUES (?, ?)'
                ' ON CONFLICT (key) DO UPDATE SET value = excluded.value', (key, str(value)))

    def last_request_at(self):
        """When this server last asked upstream, so a restart keeps to the budget."""
        row = self.connection.execute('SELECT MAX(polled_at) FROM feed_polls').fetchone()
        return row[0]

    def close(self):
        self.connection.close()
