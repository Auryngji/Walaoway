"""From samples to the medians predictions use, and from polls to uptime.

A segment's time at one hour of one kind of day is the median of its newest
samples (up to samples_per_bucket, none older than window_days). Samples
carried over from the old recorder have no time, so they count only after
every timed sample, and fall out of use as real ones arrive.

Outliers are dropped by distance from the median in scaled MADs, once there
are enough samples for the MAD to mean anything. The spread never goes below
10% of the median or 5 seconds: a bucket whose samples mostly agree to the
second would otherwise throw away everything a second off.

Medians are recomputed hourly for the buckets that gained samples since the
last run (tracked by sample id), and for everything nightly, so buckets whose
samples age out of the window are refreshed too.
"""

import statistics

MAD_TO_SD = 1.4826
MIN_SPREAD_S = 5.0
MIN_SPREAD_SHARE = 0.10


def robust(seconds, min_samples, mads):
    """(median, mad, kept, dropped) of one bucket's samples."""
    middle = statistics.median(seconds)
    if len(seconds) >= min_samples:
        mad = statistics.median(abs(s - middle) for s in seconds)
        spread = max(mads * MAD_TO_SD * mad, MIN_SPREAD_SHARE * middle, MIN_SPREAD_S)
        kept = [s for s in seconds if abs(s - middle) <= spread]
    else:
        kept = list(seconds)
    middle = statistics.median(kept)
    mad = statistics.median(abs(s - middle) for s in kept)
    return middle, mad, len(kept), len(seconds) - len(kept)


def recompute(db, now, learning, full=False):
    """Refresh segment_stats. Returns how many buckets were recomputed."""
    connection = db.connection
    watermark = 0 if full else int(db.get_meta('stats_watermark', 0))
    top = connection.execute('SELECT COALESCE(MAX(id), 0) FROM segment_samples').fetchone()[0]
    buckets = connection.execute(
        'SELECT DISTINCT segment_id, day_type, hour FROM segment_samples WHERE id > ?', (watermark,)).fetchall()
    if full:
        # Also every bucket that has a median but may no longer have samples.
        buckets = set(buckets) | set(connection.execute(
            'SELECT segment_id, day_type, hour FROM segment_stats').fetchall())

    oldest = now - learning.window_days * 86_400
    with connection:
        for segment_id, day_type, hour in buckets:
            seconds = [row[0] for row in connection.execute(
                'SELECT seconds FROM segment_samples'
                ' WHERE segment_id = ? AND day_type = ? AND hour = ?'
                ' AND (observed_at IS NULL OR observed_at >= ?)'
                ' ORDER BY observed_at IS NULL, observed_at DESC, id DESC LIMIT ?',
                (segment_id, day_type, hour, oldest, learning.samples_per_bucket))]
            if not seconds:
                connection.execute('DELETE FROM segment_stats WHERE segment_id = ? AND day_type = ? AND hour = ?',
                                   (segment_id, day_type, hour))
                continue
            median, mad, kept, dropped = robust(seconds, learning.outlier_min_samples, learning.outlier_mads)
            connection.execute(
                'INSERT INTO segment_stats (segment_id, day_type, hour, median_s, mad_s, sample_count,'
                ' dropped_count, computed_at) VALUES (?, ?, ?, ?, ?, ?, ?, ?)'
                ' ON CONFLICT (segment_id, day_type, hour) DO UPDATE SET median_s = excluded.median_s,'
                ' mad_s = excluded.mad_s, sample_count = excluded.sample_count,'
                ' dropped_count = excluded.dropped_count, computed_at = excluded.computed_at',
                (segment_id, day_type, hour, round(median, 1), round(mad, 1), kept, dropped, now))
        connection.execute(
            'INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value',
            ('stats_watermark', str(top)))
    return len(buckets)


def trusted(db, min_samples):
    """
    The medians predictions may use: {(feed, route, direction, from, to): {(day_type, hour): seconds}}.

    A median over fewer than min_samples samples is left out, so a segment
    seen twice does not outrank the speed formula.
    """
    learned = {}
    for feed, route, direction, from_stop, to_stop, day_type, hour, median in db.connection.execute(
            'SELECT s.feed, s.route_id, s.direction, s.from_stop, s.to_stop, t.day_type, t.hour, t.median_s'
            ' FROM segment_stats t JOIN segments s ON s.id = t.segment_id WHERE t.sample_count >= ?',
            (min_samples,)):
        learned.setdefault((feed, route, direction, from_stop, to_stop), {})[(day_type, hour)] = median
    return learned


def prune_samples(db, now, learning):
    """Drop samples past retention, and all but the newest few per bucket. Returns how many."""
    connection = db.connection
    with connection:
        aged = connection.execute(
            'DELETE FROM segment_samples WHERE observed_at IS NOT NULL AND observed_at < ?',
            (now - learning.sample_retention_days * 86_400,)).rowcount
        crowded = connection.execute(
            'DELETE FROM segment_samples WHERE id IN ('
            ' SELECT id FROM ('
            '  SELECT id, ROW_NUMBER() OVER (PARTITION BY segment_id, day_type, hour'
            '   ORDER BY observed_at IS NULL, observed_at DESC, id DESC) AS rank'
            '  FROM segment_samples)'
            ' WHERE rank > ?)', (learning.samples_kept_per_bucket,)).rowcount
    return aged + crowded


def roll_up_uptime(db, now):
    """Summarise every finished hour of realtime polls not yet summarised. Returns hours written."""
    connection = db.connection
    this_hour = int(now // 3600) * 3600
    since = db.get_meta('uptime_through')
    if since is None:
        first = connection.execute("SELECT MIN(polled_at) FROM feed_polls WHERE kind = 'realtime'").fetchone()[0]
        if first is None:
            return 0
        since = int(first // 3600) * 3600
    since = float(since)
    if since >= this_hour:
        return 0

    with connection:
        written = connection.execute(
            'INSERT INTO feed_uptime_hourly (feed, hour_start, polls, ok, empty, unchanged, failed,'
            ' throttled, vehicles_avg)'
            " SELECT feed, CAST(polled_at / 3600 AS INTEGER) * 3600 AS hour_start, COUNT(*),"
            " SUM(outcome = 'ok'), SUM(outcome = 'empty'), SUM(outcome = 'unchanged'),"
            " SUM(outcome = 'failed'), SUM(outcome = 'throttled'),"
            " AVG(CASE WHEN outcome = 'ok' THEN vehicle_count END)"
            " FROM feed_polls WHERE kind = 'realtime' AND polled_at >= ? AND polled_at < ?"
            ' GROUP BY feed, hour_start'
            ' ON CONFLICT (feed, hour_start) DO UPDATE SET polls = excluded.polls, ok = excluded.ok,'
            ' empty = excluded.empty, unchanged = excluded.unchanged, failed = excluded.failed,'
            ' throttled = excluded.throttled, vehicles_avg = excluded.vehicles_avg',
            (since, this_hour)).rowcount
        connection.execute(
            'INSERT INTO meta (key, value) VALUES (?, ?) ON CONFLICT (key) DO UPDATE SET value = excluded.value',
            ('uptime_through', str(this_hour)))
    return written
