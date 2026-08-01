"""Which reported positions are worth keeping.

A feed hands over whatever its buses said. Some of it is wrong in ways that
would put a dot somewhere false: no fix (0,0 is the Gulf of Guinea), a place
far outside the network, a time in the future (one MRT feeder bus reported a
date three years ahead on 29 Sep 2026), or a report so old the bus has long
moved on. Those are dropped here, once, and counted, so a feed that suddenly
drops most of its buses shows up in the poll log rather than as a quiet map.

A speed that no bus can do is not a reason to lose the position, only the
speed.
"""

import dataclasses
import math
from collections import Counter

NO_FIX = 'no_fix'
OUT_OF_BOUNDS = 'out_of_bounds'
NO_TIME = 'no_time'
FUTURE = 'future'
TOO_OLD = 'too_old'
DUPLICATE = 'duplicate'


def _inside(boxes, margin, lon, lat):
    return any(west - margin <= lon <= east + margin and south - margin <= lat <= north + margin
               for west, south, east, north in boxes)


def validate(vehicles, *, boxes, now, vehicles_config):
    """
    (kept, rejected) where `rejected` counts the dropped positions by reason.

    `boxes` are the [west, south, east, north] boxes of the regions this feed
    belongs to. Of two reports for one vehicle, the newer is kept.
    """
    rules = vehicles_config
    max_speed_mps = rules.max_speed_kmh / 3.6
    rejected = Counter()
    newest = {}

    for bus in vehicles:
        if not (math.isfinite(bus.lat) and math.isfinite(bus.lon)) or (bus.lat == 0 and bus.lon == 0):
            rejected[NO_FIX] += 1
            continue
        if not _inside(boxes, rules.bounds_margin_deg, bus.lon, bus.lat):
            rejected[OUT_OF_BOUNDS] += 1
            continue
        if not bus.position_timestamp:
            rejected[NO_TIME] += 1
            continue
        if bus.position_timestamp > now + rules.future_tolerance_s:
            rejected[FUTURE] += 1
            continue
        if now - bus.position_timestamp > rules.hide_after_s:
            rejected[TOO_OLD] += 1
            continue

        if bus.speed_mps is not None and not 0 <= bus.speed_mps <= max_speed_mps:
            bus = dataclasses.replace(bus, speed_mps=None)

        held = newest.get(bus.vehicle_id)
        if held is None:
            newest[bus.vehicle_id] = bus
        else:
            rejected[DUPLICATE] += 1
            if bus.position_timestamp > held.position_timestamp:
                newest[bus.vehicle_id] = bus

    return list(newest.values()), rejected
