"""Minutes until the next bus, at every stop of every direction.

For each bus placed on its line, time is added up stop by stop from where it
reported, each stretch costed by the first of:

1. learned: the median time this network's buses took on that stretch at that
   hour of that kind of day (or the hour either side), once enough samples
   back it;
2. speed: a speed for the bus, chosen by prediction.speed_source (below);
3. fallback: a flat city average.

The stretch the bus is part-way along takes its share of the learned time. An
arrival is labelled with the weakest basis any stretch before it used, so
"learned" means learned all the way.

Arrivals are counted from when the bus reported, not when it was heard, so a
position half a minute old does not make every arrival half a minute late.
A stop shows the soonest two approaching buses; anything past the horizon is
left out rather than shown as a figure nobody should trust.

Between polls, an arrival that moved by less than a minute and a half is
averaged with where it was, so a board does not twitch with GPS noise; a bigger
move is a real change and goes straight through.

With no live bus on a direction while its feed is down or degraded, the
timetable stands in: its next departures where it has exact times, or "about
every N minutes" where it only has frequencies (Rapid KL).
"""

from dataclasses import dataclass

# Where nothing is learned, prediction.speed_source says what a stretch is
# costed at, one of SPEED_SOURCES:
#   reported  the speed the bus reports, if it is moving
#   measured  its speed along the line over its last reports
#   flat      the city average (prediction.fallback_speed_kmh)
#   blend     the mean of its average speed since its run began and the city average
from worker.config import SPEED_SOURCES  # noqa: F401  (re-exported for callers)
from worker.learn import day_and_hour

LIVE, SCHEDULED = 'live', 'scheduled'
LEARNED, SPEED, FALLBACK = 'learned', 'speed', 'fallback'
TIMETABLE, HEADWAY = 'timetable', 'headway'
WEAKNESS = {LEARNED: 0, SPEED: 1, FALLBACK: 2}

SMOOTH_WITHIN_S = 90
SMOOTH_WEIGHT = 0.5
DUE_GRACE_S = 60     # an arrival this far past is still shown, as due
PER_STOP = 2


@dataclass(frozen=True)
class Arrival:
    stop_index: int            # in the direction's own stop list
    at: float | None           # epoch seconds; None for a headway
    vehicle_id: str | None
    type: str                  # live | scheduled
    basis: str                 # learned | speed | fallback | timetable | headway
    headway_s: float | None = None


def _occurrences(stop_ids):
    """(stop_id, nth time it is visited) per index: how a loop's repeated stop is told apart."""
    seen, out = {}, []
    for stop_id in stop_ids:
        seen[stop_id] = seen.get(stop_id, 0) + 1
        out.append((stop_id, seen[stop_id]))
    return out


class Predictor:
    def __init__(self, config):
        self.offset_s = config.timezone_offset_s
        self.speed_source = config.prediction.speed_source
        self.fallback_mps = config.prediction.fallback_speed_kmh / 3.6
        self.min_speed_mps = config.prediction.min_plausible_speed_kmh / 3.6
        self.horizon_s = config.prediction.max_eta_min * 60
        self.learned = {}
        self.smoothed = {}
        self._maps = {}

    def use_learned(self, learned):
        """{(feed, route, direction, from, to): {(day_type, hour): seconds}} from aggregate.trusted."""
        self.learned = learned

    # ── One bus ───────────────────────────────────────────────────────────

    def _learned(self, feed_id, pattern, a, b, when):
        times = self.learned.get((feed_id, pattern.route_id, pattern.direction,
                                  pattern.stop_ids[a], pattern.stop_ids[b]))
        if not times:
            return None
        day_type, hour = day_and_hour(when, self.offset_s)
        for h in (hour, (hour - 1) % 24, (hour + 1) % 24):
            if (day_type, h) in times:
                return times[(day_type, h)]
        return None

    def _speed(self, match, source):
        """The speed a bus is costed at where nothing is learned, or None for the flat fallback."""
        if source == 'flat':
            return None
        if source == 'blend':
            trip = match.trip_speed_mps
            return None if trip is None else (trip + self.fallback_mps) / 2
        speed = match.speed_mps if source == 'measured' else match.vehicle.speed_mps
        return speed if speed is not None and speed >= self.min_speed_mps else None

    def vehicle_arrivals(self, feed_id, match, now, use_learned=True, speed_source=None):
        """
        [(stop index in match.pattern, epoch, basis)] for the stops ahead of one bus.

        speed_source picks the speed used where nothing is learned (SPEED_SOURCES);
        worker/replay.py compares them.
        """
        pattern, along, bus = match.pattern, match.along, match.vehicle
        clock = float(bus.position_timestamp or bus.received_at)
        speed = self._speed(match, speed_source or self.speed_source)

        out = []
        cursor = along
        previous = None
        weakest = LEARNED
        for index, at in enumerate(pattern.stop_at):
            if at is None:
                continue
            if at <= along:
                previous = index
                continue
            ahead = at - cursor
            seconds, basis = None, None
            if use_learned and previous is not None:
                whole = at - pattern.stop_at[previous]
                median = self._learned(feed_id, pattern, previous, index, clock)
                if median is not None and whole > 0:
                    seconds, basis = median * min(1.0, ahead / whole), LEARNED
            if seconds is None:
                seconds, basis = (ahead / speed, SPEED) if speed else (ahead / self.fallback_mps, FALLBACK)
            if WEAKNESS[basis] > WEAKNESS[weakest]:
                weakest = basis
            clock += seconds
            cursor, previous = at, index
            if clock - now > self.horizon_s:
                break
            out.append((index, clock, weakest))
        return out

    # ── One direction's board ─────────────────────────────────────────────

    def _map(self, source, target):
        """Stop index in `source` -> stop index in `target`, by stop and visit."""
        key = (source.shape.id, target.shape.id)
        if key not in self._maps:
            where = {occurrence: i for i, occurrence in enumerate(_occurrences(target.stop_ids))}
            self._maps[key] = [where.get(o) for o in _occurrences(source.stop_ids)]
        return self._maps[key]

    def _smooth(self, key, at):
        held = self.smoothed.get(key)
        if held is not None and abs(at - held) <= SMOOTH_WITHIN_S:
            at = held + (at - held) * SMOOTH_WEIGHT
        self.smoothed[key] = at
        return at

    def board(self, feed_id, route, direction, matches, now, schedule=None, feed_state=None):
        """Arrivals per stop of one direction: a list, one entry per stop, of Arrival."""
        target = direction.pattern
        stops = [[] for _ in target.stop_ids]
        live = [m for m in matches if m.placed and m.direction is direction]

        for m in live:
            mapping = None if m.pattern is target else self._map(m.pattern, target)
            for index, at, basis in self.vehicle_arrivals(feed_id, m, now):
                j = index if mapping is None else mapping[index]
                if j is None:
                    continue
                at = self._smooth((m.vehicle.vehicle_id, target.shape.id, j), at)
                if at >= now - DUE_GRACE_S:
                    stops[j].append(Arrival(j, at, m.vehicle.vehicle_id, LIVE, basis))

        for j, found in enumerate(stops):
            found.sort(key=lambda a: a.at)
            del found[PER_STOP:]

        if not live and schedule is not None and feed_state in ('down', 'degraded'):
            self._timetabled(route, direction, now, schedule, stops)
        return stops

    def _timetabled(self, route, direction, now, schedule, stops):
        headway = schedule.headway(route.id, direction.id, now)
        for j, stop_id in enumerate(direction.pattern.stop_ids):
            if headway:
                stops[j] = [Arrival(j, None, None, SCHEDULED, HEADWAY, headway)]
                continue
            stops[j] = [Arrival(j, t, None, SCHEDULED, TIMETABLE)
                        for t in schedule.next_arrivals(route.id, direction.id, stop_id, now,
                                                        count=PER_STOP, within_s=self.horizon_s)]

    def forget_before(self, t):
        """Drop smoothing state for arrivals long past."""
        for key in [k for k, at in self.smoothed.items() if at < t]:
            del self.smoothed[key]
