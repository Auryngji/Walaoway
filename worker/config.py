"""The one config file, read and checked.

Everything that differs between cities or that someone might want to tune lives
in config/walaoway.json. This module turns it into plain objects and refuses a
file that would misbehave at run time: a region naming a feed that does not
exist, bounds the wrong way round, or polling that would spend more requests
than the upstream limit allows.
"""

import json
import math
from dataclasses import dataclass


class ConfigError(ValueError):
    """The config file is wrong. The message says where."""


@dataclass(frozen=True)
class Feed:
    id: str
    name: str  # what a banner calls it: "Rapid KL"
    adapter: str
    enabled: bool
    realtime_url: str
    static_url: str
    speed_unit: str


@dataclass(frozen=True)
class Region:
    id: str
    name: str
    feeds: tuple
    bounds: tuple  # (west, south, east, north)

    @property
    def center(self):
        west, south, east, north = self.bounds
        return ((west + east) / 2, (south + north) / 2)


@dataclass(frozen=True)
class Polling:
    rate_limit_per_minute: float
    burst: int
    interval_s: float
    down_interval_s: float
    off_hours_interval_s: float
    retry_backoff_s: tuple
    throttled_backoff_s: float
    throttled_backoff_max_s: float
    unchanged_recheck_s: float
    unchanged_rechecks_per_cycle: int
    empty_polls_before_down: int
    failing_down_after_s: float
    stale_after_s: float
    request_timeout_s: float
    static_timeout_s: float
    static_refresh_at: int  # seconds after local midnight
    static_retry_s: float
    user_agent: str


@dataclass(frozen=True)
class ServiceHours:
    default_start: int  # seconds after local midnight
    default_end: int
    margin_s: int


@dataclass(frozen=True)
class Vehicles:
    fade_half_life_s: float
    fade_floor: float
    hide_after_s: float
    future_tolerance_s: float
    bounds_margin_deg: float
    max_speed_kmh: float
    off_route_m: float


@dataclass(frozen=True)
class Prediction:
    fallback_speed_kmh: float
    speed_source: str  # see worker.predict.SPEED_SOURCES
    min_plausible_speed_kmh: float
    max_eta_min: float
    min_samples: int


@dataclass(frozen=True)
class Learning:
    reset_gap_s: float            # a bus silent this long starts a new story
    backwards_tolerance_m: float  # GPS jitter backwards that still counts as standing still
    min_seconds: float            # a stop-to-stop time shorter than this is noise
    max_seconds: float
    min_speed_kmh: float          # slower than this over a segment, plus dwell, is not a trip
    max_speed_kmh: float
    max_dwell_s: float
    samples_per_bucket: int       # newest samples a median is taken over
    window_days: float            # and no older than this
    outlier_min_samples: int      # below this, no outlier filtering
    outlier_mads: float           # how many scaled MADs from the median is an outlier
    sample_retention_days: float
    samples_kept_per_bucket: int


@dataclass(frozen=True)
class Storage:
    raw_retention_days: int
    nightly_at: int  # seconds after local midnight: full recompute, pruning, backup
    backups_kept: int


@dataclass(frozen=True)
class Config:
    timezone_offset_s: int
    attribution: str
    feeds: dict  # id -> Feed, enabled or not
    regions: tuple
    polling: Polling
    service_hours: ServiceHours
    vehicles: Vehicles
    prediction: Prediction
    learning: Learning
    storage: Storage

    @property
    def enabled_feeds(self):
        return [feed for feed in self.feeds.values() if feed.enabled]

    def bounds_of(self, feed_id):
        """Every region box this feed belongs to."""
        return [region.bounds for region in self.regions if feed_id in region.feeds]


SPEED_UNITS = ('kmh', 'mps')
# Kept here rather than imported, so the config reader depends on nothing.
SPEED_SOURCES = ('reported', 'measured', 'flat', 'blend')


def load(path):
    """Read and check the config file at `path`."""
    try:
        with open(path, encoding='utf-8') as fh:
            raw = json.load(fh)
    except OSError as err:
        raise ConfigError(f'{path}: cannot read ({err.strerror})') from err
    except json.JSONDecodeError as err:
        raise ConfigError(f'{path}: not valid JSON ({err})') from err
    return parse(raw)


def parse(raw):
    """Check a config already read into Python objects."""
    if not isinstance(raw, dict):
        raise ConfigError('the config must be a JSON object')

    feeds = {feed_id: _feed(feed_id, body) for feed_id, body in _section(raw, 'feeds').items()}
    if not feeds:
        raise ConfigError('feeds: at least one feed is needed')

    regions = tuple(_region(i, body, feeds) for i, body in enumerate(_get(raw, 'regions', list)))
    ids = [region.id for region in regions]
    if len(set(ids)) != len(ids):
        raise ConfigError('regions: two regions share an id')

    for feed in feeds.values():
        if feed.enabled and not any(feed.id in region.feeds for region in regions):
            raise ConfigError(f'feeds.{feed.id}: enabled but in no region, so there is no box to check its buses against')

    polling = _polling(_section(raw, 'polling'))
    _check_budget(polling, [feed for feed in feeds.values() if feed.enabled])

    return Config(
        timezone_offset_s=int(_number(raw, 'timezone_offset_hours', low=-12, high=14) * 3600),
        attribution=_get(raw, 'attribution', str),
        feeds=feeds,
        regions=regions,
        polling=polling,
        service_hours=_service_hours(_section(raw, 'service_hours')),
        vehicles=_vehicles(_section(raw, 'vehicles')),
        prediction=_prediction(_section(raw, 'prediction')),
        learning=_learning(_section(raw, 'learning')),
        storage=_storage(_section(raw, 'storage')),
    )


def _check_budget(polling, enabled):
    """
    Refuse polling that cannot fit the upstream limit.

    Only the regular cadence is counted. Retries and re-checks are spare
    capacity the rate limiter hands out when there is some; if the cadence
    alone overspends, every feed falls behind all day and nothing says why.
    """
    per_minute = len(enabled) * 60 / polling.interval_s
    if per_minute > polling.rate_limit_per_minute:
        raise ConfigError(
            f'polling: {len(enabled)} feeds every {polling.interval_s:g}s is '
            f'{per_minute:.1f} requests a minute, over the limit of '
            f'{polling.rate_limit_per_minute:g}. Poll less often or disable a feed.'
        )


def _feed(feed_id, body):
    where = f'feeds.{feed_id}'
    if not isinstance(body, dict):
        raise ConfigError(f'{where}: must be an object')
    unit = _get(body, 'speed_unit', str, where)
    if unit not in SPEED_UNITS:
        raise ConfigError(f'{where}.speed_unit: "{unit}" is not one of {", ".join(SPEED_UNITS)}')
    return Feed(
        id=feed_id,
        name=_get(body, 'name', str, where),
        adapter=_get(body, 'adapter', str, where),
        enabled=_get(body, 'enabled', bool, where),
        realtime_url=_url(body, 'realtime_url', where),
        static_url=_url(body, 'static_url', where),
        speed_unit=unit,
    )


def _region(i, body, feeds):
    where = f'regions[{i}]'
    if not isinstance(body, dict):
        raise ConfigError(f'{where}: must be an object')
    region_feeds = tuple(_get(body, 'feeds', list, where))
    for feed_id in region_feeds:
        if feed_id not in feeds:
            raise ConfigError(f'{where}.feeds: "{feed_id}" is not a feed in the feeds section')
    bounds = _get(body, 'bounds', list, where)
    if len(bounds) != 4 or not all(isinstance(v, (int, float)) and math.isfinite(v) for v in bounds):
        raise ConfigError(f'{where}.bounds: must be four numbers, [west, south, east, north]')
    west, south, east, north = bounds
    if not (-180 <= west < east <= 180 and -90 <= south < north <= 90):
        raise ConfigError(f'{where}.bounds: must be [west, south, east, north] with west < east and south < north')
    return Region(
        id=_get(body, 'id', str, where),
        name=_get(body, 'name', str, where),
        feeds=region_feeds,
        bounds=tuple(float(v) for v in bounds),
    )


def _polling(body):
    where = 'polling'
    backoff = _get(body, 'retry_backoff_s', list, where)
    if not all(isinstance(v, (int, float)) and v > 0 for v in backoff):
        raise ConfigError(f'{where}.retry_backoff_s: must be a list of positive numbers of seconds')
    return Polling(
        rate_limit_per_minute=_number(body, 'rate_limit_per_minute', low=0.1, where=where),
        burst=int(_number(body, 'burst', low=1, where=where)),
        interval_s=_number(body, 'interval_s', low=1, where=where),
        down_interval_s=_number(body, 'down_interval_s', low=1, where=where),
        off_hours_interval_s=_number(body, 'off_hours_interval_s', low=1, where=where),
        retry_backoff_s=tuple(float(v) for v in backoff),
        throttled_backoff_s=_number(body, 'throttled_backoff_s', low=1, where=where),
        throttled_backoff_max_s=_number(body, 'throttled_backoff_max_s', low=1, where=where),
        unchanged_recheck_s=_number(body, 'unchanged_recheck_s', low=1, where=where),
        unchanged_rechecks_per_cycle=int(_number(body, 'unchanged_rechecks_per_cycle', low=0, where=where)),
        empty_polls_before_down=int(_number(body, 'empty_polls_before_down', low=1, where=where)),
        failing_down_after_s=_number(body, 'failing_down_after_s', low=0, where=where),
        stale_after_s=_number(body, 'stale_after_s', low=1, where=where),
        request_timeout_s=_number(body, 'request_timeout_s', low=1, where=where),
        static_timeout_s=_number(body, 'static_timeout_s', low=1, where=where),
        static_refresh_at=_clock(body, 'static_refresh_at', where),
        static_retry_s=_number(body, 'static_retry_s', low=60, where=where),
        user_agent=_get(body, 'user_agent', str, where),
    )


def _service_hours(body):
    where = 'service_hours'
    return ServiceHours(
        default_start=_clock(body, 'default_start', where),
        default_end=_clock(body, 'default_end', where),
        margin_s=int(_number(body, 'margin_min', low=0, where=where) * 60),
    )


def _vehicles(body):
    where = 'vehicles'
    return Vehicles(
        fade_half_life_s=_number(body, 'fade_half_life_s', low=0.1, where=where),
        fade_floor=_number(body, 'fade_floor', low=0, high=1, where=where),
        hide_after_s=_number(body, 'hide_after_s', low=1, where=where),
        future_tolerance_s=_number(body, 'future_tolerance_s', low=0, where=where),
        bounds_margin_deg=_number(body, 'bounds_margin_deg', low=0, high=5, where=where),
        max_speed_kmh=_number(body, 'max_speed_kmh', low=1, where=where),
        off_route_m=_number(body, 'off_route_m', low=1, where=where),
    )


def _prediction(body):
    where = 'prediction'
    source = _get(body, 'speed_source', str, where)
    if source not in SPEED_SOURCES:
        raise ConfigError(f'{where}.speed_source: "{source}" is not one of {", ".join(SPEED_SOURCES)}')
    return Prediction(
        fallback_speed_kmh=_number(body, 'fallback_speed_kmh', low=1, where=where),
        speed_source=source,
        min_plausible_speed_kmh=_number(body, 'min_plausible_speed_kmh', low=0, where=where),
        max_eta_min=_number(body, 'max_eta_min', low=1, where=where),
        min_samples=int(_number(body, 'min_samples', low=1, where=where)),
    )


def _storage(body):
    where = 'storage'
    return Storage(
        raw_retention_days=int(_number(body, 'raw_retention_days', low=1, where=where)),
        nightly_at=_clock(body, 'nightly_at', where),
        backups_kept=int(_number(body, 'backups_kept', low=1, where=where)),
    )


def _learning(body):
    where = 'learning'
    learning = Learning(
        reset_gap_s=_number(body, 'reset_gap_s', low=1, where=where),
        backwards_tolerance_m=_number(body, 'backwards_tolerance_m', low=0, where=where),
        min_seconds=_number(body, 'min_seconds', low=0, where=where),
        max_seconds=_number(body, 'max_seconds', low=1, where=where),
        min_speed_kmh=_number(body, 'min_speed_kmh', low=0.1, where=where),
        max_speed_kmh=_number(body, 'max_speed_kmh', low=1, where=where),
        max_dwell_s=_number(body, 'max_dwell_s', low=0, where=where),
        samples_per_bucket=int(_number(body, 'samples_per_bucket', low=1, where=where)),
        window_days=_number(body, 'window_days', low=1, where=where),
        outlier_min_samples=int(_number(body, 'outlier_min_samples', low=3, where=where)),
        outlier_mads=_number(body, 'outlier_mads', low=1, where=where),
        sample_retention_days=_number(body, 'sample_retention_days', low=1, where=where),
        samples_kept_per_bucket=int(_number(body, 'samples_kept_per_bucket', low=1, where=where)),
    )
    if learning.min_speed_kmh >= learning.max_speed_kmh:
        raise ConfigError(f'{where}: min_speed_kmh must be below max_speed_kmh')
    if learning.samples_kept_per_bucket < learning.samples_per_bucket:
        raise ConfigError(f'{where}: samples_kept_per_bucket must be at least samples_per_bucket')
    return learning


# ── Small readers, each naming the key it failed on ───────────────────────

def _section(raw, key):
    return _get(raw, key, dict)


def _get(body, key, kind, where=''):
    path = f'{where}.{key}' if where else key
    if key not in body:
        raise ConfigError(f'{path}: missing')
    value = body[key]
    # bool is an int in Python; a number where true/false was meant is a typo.
    if kind is not bool and isinstance(value, bool) or not isinstance(value, kind):
        raise ConfigError(f'{path}: must be {kind.__name__}')
    return value


def _number(body, key, low=None, high=None, where=''):
    path = f'{where}.{key}' if where else key
    if key not in body:
        raise ConfigError(f'{path}: missing')
    value = body[key]
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise ConfigError(f'{path}: must be a number')
    if low is not None and value < low or high is not None and value > high:
        raise ConfigError(f'{path}: {value} is outside {low}..{high}')
    return float(value)


def _url(body, key, where):
    value = _get(body, key, str, where)
    if not value.startswith(('https://', 'http://')):
        raise ConfigError(f'{where}.{key}: must be an http(s) URL')
    return value


def _clock(body, key, where):
    """"HH:MM" as seconds after midnight."""
    value = _get(body, key, str, where)
    try:
        hours, minutes = value.split(':')
        seconds = int(hours) * 3600 + int(minutes) * 60
    except ValueError:
        raise ConfigError(f'{where}.{key}: "{value}" is not HH:MM') from None
    if not 0 <= seconds < 24 * 3600 or not 0 <= int(minutes) < 60:
        raise ConfigError(f'{where}.{key}: "{value}" is not a time of day')
    return seconds
