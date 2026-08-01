"""Learn how long buses take between stops, from the buses themselves.

The old recorder's method (deploy/recorder/record.py, retired; see git
history), moved into the worker. Every Rapid bus is a floating probe: it reports about once a minute, and the
time between passing one stop and the next already includes traffic, dwell and
the road. Each bus is followed along its trip's shape, a stop counts as passed
when the bus goes from one side of it to the other between two reports, and the
passing time is interpolated between them.

The honesty rules are the recorder's, with two of its gaps closed:

- a report more than off_route_m from the shape is a diversion and teaches
  nothing;
- a long silence or a change of shape starts the bus's story again, rather than
  inventing a leg of it;
- moving backwards past GPS jitter starts it again too, but a few metres back
  is a bus standing still (the recorder reset on any step back);
- the same report seen twice is nothing new (the recorder reset on it, which
  lost the chain every time a poll came before the bus's next report).

Each bus is also kept to the stretch of shape it could have covered since its
last report, so on a loop it stays on the leg it is on.
"""

import datetime
from dataclasses import dataclass

from worker.network import locate

SEARCH_SLACK_M = 100


@dataclass(frozen=True)
class Sample:
    feed_id: str
    route_id: str
    direction: str
    from_stop: str
    to_stop: str
    length_m: float
    seconds: float
    observed_at: float  # when the bus passed from_stop, epoch seconds
    day_type: str       # wd | we, in local time
    hour: int           # 0-23, local


@dataclass
class _Trail:
    shape_id: str
    along: float
    at: int
    crossed: tuple | None = None  # (stop index, time) of the last stop passed


def day_and_hour(t, offset_s):
    local = datetime.datetime.fromtimestamp(t + offset_s, datetime.timezone.utc)
    return ('we' if local.weekday() >= 5 else 'wd'), local.hour


class Learner:
    def __init__(self, config):
        self.rules = config.learning
        self.off_route_m = config.vehicles.off_route_m
        self.offset_s = config.timezone_offset_s
        self.max_speed_mps = self.rules.max_speed_kmh / 3.6
        self.min_speed_mps = self.rules.min_speed_kmh / 3.6
        self.networks = {}
        self.trails = {}

    def use(self, feed_id, network):
        self.networks[feed_id] = network

    def plausible(self, seconds, length_m):
        """Whether a stop-to-stop time could be a bus driving that far."""
        if length_m <= 0:
            return False
        fastest = max(self.rules.min_seconds, length_m / self.max_speed_mps)
        slowest = min(self.rules.max_seconds, length_m / self.min_speed_mps + self.rules.max_dwell_s)
        return fastest <= seconds <= slowest

    def observe(self, feed_id, vehicles):
        """Follow each bus one report further. Returns the segments completed."""
        network = self.networks.get(feed_id)
        if network is None:
            return []

        samples = []
        newest = 0
        for bus in vehicles:
            newest = max(newest, bus.position_timestamp)
            self._follow(feed_id, network, bus, samples)

        # Forget buses that have gone quiet; they start again when they return.
        for key in [k for k, trail in self.trails.items()
                    if k[0] == feed_id and newest - trail.at > self.rules.reset_gap_s]:
            del self.trails[key]
        return samples

    def _follow(self, feed_id, network, bus, samples):
        key = (feed_id, bus.vehicle_id)
        pattern = network.pattern_of_trip(bus.trip_id) if bus.trip_id else None
        if pattern is None or sum(at is not None for at in pattern.stop_at) < 2:
            self.trails.pop(key, None)
            return

        shape = pattern.shape
        t = bus.position_timestamp
        was = self.trails.get(key)
        if was is not None and was.shape_id == shape.id and t <= was.at:
            return  # the same report again, or an older one: nothing new

        continuing = (was is not None and was.shape_id == shape.id
                      and t - was.at <= self.rules.reset_gap_s)
        if continuing:
            reach = (t - was.at) * self.max_speed_mps + SEARCH_SLACK_M
            hit = locate(shape, bus.lon, bus.lat,
                         start=was.along - self.rules.backwards_tolerance_m, end=was.along + reach)
        else:
            hit = locate(shape, bus.lon, bus.lat)

        if hit is None or hit.off > self.off_route_m:
            self.trails.pop(key, None)
            return
        if not continuing or hit.along < was.along - self.rules.backwards_tolerance_m:
            self.trails[key] = _Trail(shape.id, hit.along, t)
            return

        along = max(hit.along, was.along)  # a step back within jitter is standing still
        span = along - was.along
        # A segment runs from one placed stop to the next placed one, so a stop
        # that could not be placed on the shape does not break the chain.
        previous = None
        for index, stop_at in enumerate(pattern.stop_at):
            if stop_at is None:
                continue
            before, previous = previous, index
            if not was.along < stop_at <= along:
                continue
            passed = was.at + (t - was.at) * ((stop_at - was.along) / span if span > 0 else 0)
            if was.crossed is not None and before is not None and was.crossed[0] == before:
                length = stop_at - pattern.stop_at[before]
                seconds = passed - was.crossed[1]
                if self.plausible(seconds, length):
                    day_type, hour = day_and_hour(was.crossed[1], self.offset_s)
                    samples.append(Sample(
                        feed_id=feed_id, route_id=pattern.route_id, direction=pattern.direction,
                        from_stop=pattern.stop_ids[before], to_stop=pattern.stop_ids[index],
                        length_m=length, seconds=round(seconds, 1), observed_at=was.crossed[1],
                        day_type=day_type, hour=hour))
            was.crossed = (index, passed)

        was.along = along
        was.at = t
