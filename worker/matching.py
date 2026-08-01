"""Which route, which direction, and how far along it: each bus, each poll.

A bus whose trip the timetable knows is on that trip's shape. A bus whose trip
it does not know (a tenth of MRT feeder buses and a third of Penang's on
29 Sep 2026) is put on its route by the code it reports, and the direction is
chosen from the route's shapes:

1. the one it was on last poll, if it has kept moving forward along it;
2. otherwise one whose line runs the way the bus is heading;
3. otherwise the one it is nearest.

Every bus is kept to the stretch of its shape it could have covered since its
last report, so on a loop (most feeder routes) it stays on its leg and a bus
back at the hub is at the end of its trip, not the start. A bus further than
off_route_m from every candidate is on a diversion: it is still shown where
it is, but not placed on a line and given no arrival times.

Speed along the line is measured between reports and smoothed, for the app to
animate with; the bus's own reported speed stands in until there are two
reports to measure between.
"""

from dataclasses import dataclass

from worker.network import bearing_at, locate

SEARCH_SLACK_M = 100
HEADING_AGREES_DEG = 90
MOVING_MPS = 1.5  # below this a reported bearing is likely stale


@dataclass(frozen=True)
class Match:
    vehicle: object
    route: object           # catalog.Route, or None for a route the timetable lacks
    direction: object       # catalog.Direction, or None
    pattern: object         # network.Pattern the bus is on (may be a variant of direction.pattern)
    along: float | None     # metres along `pattern`
    speed_mps: float | None
    heading: float | None
    matched_by: str         # trip | route | none
    # Its average speed along the line since this run of it began, once that
    # covers TRIP_SPEED_AFTER_S: steadier than any one minute, dwell included.
    trip_speed_mps: float | None = None

    @property
    def placed(self):
        return self.pattern is not None and self.along is not None


TRIP_SPEED_AFTER_S = 120


@dataclass
class _Seen:
    shape_id: str
    along: float
    at: int
    speed: float | None
    start_along: float
    start_at: int


def _angle(a, b):
    d = abs(a - b) % 360
    return min(d, 360 - d)


class Matcher:
    def __init__(self, config):
        self.off_route_m = config.vehicles.off_route_m
        self.back_m = config.learning.backwards_tolerance_m
        self.reset_gap_s = config.learning.reset_gap_s
        self.max_speed_mps = config.learning.max_speed_kmh / 3.6
        self.min_speed_mps = config.prediction.min_plausible_speed_kmh / 3.6
        self.networks = {}
        self.catalogs = {}
        self.seen = {}

    def use(self, feed_id, network, catalog):
        self.networks[feed_id] = network
        self.catalogs[feed_id] = catalog

    def match(self, feed_id, vehicles):
        network = self.networks.get(feed_id)
        catalog = self.catalogs.get(feed_id)
        out = []
        newest = 0
        for bus in vehicles:
            newest = max(newest, bus.position_timestamp)
            out.append(self._one(feed_id, network, catalog, bus))
        for k in [k for k, s in self.seen.items() if k[0] == feed_id and newest - s.at > self.reset_gap_s]:
            del self.seen[k]
        return out

    def _one(self, feed_id, network, catalog, bus):
        unplaced = Match(bus, None, None, None, None, self._reported_speed(bus), bus.bearing, 'none')
        if network is None or catalog is None:
            return unplaced

        key = (feed_id, bus.vehicle_id)
        seen = self.seen.get(key)

        trip = network.trips.get(bus.trip_id) if bus.trip_id else None
        if trip is not None and trip[2] in network.patterns:
            route = catalog.routes.get(trip[0])
            direction = next((d for d in route.directions if d.id == trip[1]), None) if route else None
            candidates = [(direction, network.patterns[trip[2]])]
            how = 'trip'
        else:
            route = catalog.match(bus.route_id)
            if route is None:
                return unplaced
            candidates = [(d, d.pattern) for d in route.directions]
            how = 'route'

        options = []
        for direction, pattern in candidates:
            hit = self._locate(pattern, bus, seen)
            if hit is not None and hit.off <= self.off_route_m:
                options.append((self._rank(pattern, bus, seen, hit), direction, pattern, hit))
        if not options:
            self.seen.pop(key, None)
            return Match(bus, route, None, None, None, self._reported_speed(bus), bus.bearing, how)

        _, direction, pattern, hit = min(options, key=lambda option: option[0])
        speed = self._speed(pattern, bus, seen, hit.along)
        ts = bus.position_timestamp
        if self._continuing(pattern, bus, seen) and hit.along >= seen.along - self.back_m:
            start_along, start_at = seen.start_along, seen.start_at
        else:
            start_along, start_at = hit.along, ts
        trip_speed = None
        if ts - start_at >= TRIP_SPEED_AFTER_S:
            trip_speed = min(max(hit.along - start_along, 0.0) / (ts - start_at), self.max_speed_mps)
        self.seen[key] = _Seen(pattern.shape.id, hit.along, ts, speed, start_along, start_at)
        return Match(bus, route, direction, pattern, hit.along, speed,
                     bearing_at(pattern.shape, hit.along), how, trip_speed)

    def _continuing(self, pattern, bus, seen):
        return (seen is not None and seen.shape_id == pattern.shape.id
                and 0 <= bus.position_timestamp - seen.at <= self.reset_gap_s)

    def _locate(self, pattern, bus, seen):
        shape = pattern.shape
        if self._continuing(pattern, bus, seen):
            if bus.position_timestamp == seen.at:
                return _Hit(seen.along, 0.0)  # the same report again
            reach = (bus.position_timestamp - seen.at) * self.max_speed_mps + SEARCH_SLACK_M
            hit = locate(shape, bus.lon, bus.lat, start=seen.along - self.back_m, end=seen.along + reach)
            if hit is not None and hit.off <= self.off_route_m:
                return hit
        # A new trip, a long silence, or a bus that left the stretch it was on.
        return locate(shape, bus.lon, bus.lat)

    def _rank(self, pattern, bus, seen, hit):
        """Lower is better: kept moving forward on it, heading its way, nearest."""
        onward = self._continuing(pattern, bus, seen) and hit.along >= seen.along - self.back_m
        agrees = True
        moving = bus.speed_mps is None or bus.speed_mps >= MOVING_MPS
        if bus.bearing is not None and moving:
            line = bearing_at(pattern.shape, hit.along)
            agrees = line is None or _angle(bus.bearing, line) <= HEADING_AGREES_DEG
        return (not onward, not agrees, hit.off)

    def _speed(self, pattern, bus, seen, along):
        if (self._continuing(pattern, bus, seen) and bus.position_timestamp > seen.at
                and along >= seen.along - self.back_m):
            measured = min(max(along - seen.along, 0.0) / (bus.position_timestamp - seen.at), self.max_speed_mps)
            return measured if seen.speed is None else (seen.speed + measured) / 2
        if seen is not None and seen.shape_id == pattern.shape.id and bus.position_timestamp == seen.at:
            return seen.speed
        return self._reported_speed(bus)

    def _reported_speed(self, bus):
        speed = bus.speed_mps
        return speed if speed is not None and speed >= self.min_speed_mps else None


@dataclass(frozen=True)
class _Hit:
    along: float
    off: float
