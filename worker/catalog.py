"""Routes as riders know them: codes, names, and directions named by where they go.

Ported from the app's js/lib/gtfs.js, which learned the hard way what these
feeds do: the code a rider reads is route_short_name, or the long name where
a network leaves the short one empty; the live feed names routes by that code
(the MRT feeder's buses say "T114" where the timetable's route_id is
30000143), sometimes with " INBOUND" stuck on; and a direction is labelled by
the place it heads for, worked out from the route's long name, its stops and
its headsign, because direction_id alone is not aligned with any of them.

One trip pattern stands for each direction of a route: the shape most of its
trips use, the longer one on a tie. On 29 Sep 2026 only three of 350 route
directions had more than one shape.
"""

import csv
import io
import re
import zipfile
from collections import Counter
from dataclasses import dataclass

FURNITURE = {
    'HAB', 'BAS', 'BUS', 'HENTIAN', 'PERHENTIAN', 'STESEN', 'STATION', 'TERMINAL',
    'PLATFORM', 'LRT', 'MRT', 'KTM', 'BRT', 'JLN', 'JALAN', 'VIA', 'DAN', 'KE',
}
VIA = re.compile(r'\s+(via\s+.+)$', re.IGNORECASE)
ENDS = re.compile(r'\s+[~–—]\s+')
DIRECTION_SUFFIX = re.compile(r'[\s-]+(INBOUND|OUTBOUND|IN|OUT)$')


def key(value):
    """Runs of spaces collapsed, case folded: how names are compared."""
    return ' '.join(str(value or '').split()).upper()


def without_direction(value):
    """"T155 Inbound" is the T155."""
    return DIRECTION_SUFFIX.sub('', key(value))


def code_order(code):
    """Sort key for route codes as a person reads them: 12 before 100."""
    match = re.match(r'^([A-Za-z]*)(\d*)(.*)$', code) or None
    letters, number, rest = (match.groups() if match else ('', '', code))
    return (letters.upper(), int(number) if number else float('inf'), rest, code)


def _place_words(value):
    words = re.sub(r'[^A-Z0-9]+', ' ', key(value)).split()
    return {w for w in words if len(w) > 2 and not re.search(r'\d', w) and w not in FURNITURE}


def _shared(a, b):
    return len(_place_words(a) & _place_words(b))


@dataclass(frozen=True)
class Direction:
    id: str           # GTFS direction_id, or ''
    pattern: object   # network.Pattern standing for this direction
    headsign: str
    origin: str
    destination: str
    via: str


@dataclass(frozen=True)
class Route:
    feed_id: str
    id: str           # GTFS route_id
    code: str         # what riders call it
    name: str         # the long name, when it says more than the code
    directions: tuple


def _ends(name, stop_names, headsign, index):
    """(origin, destination, via) for one direction: js/lib/gtfs.js wayEnds."""
    via = VIA.search(name or '')
    trunk = name[:via.start()] if via else (name or '')
    ends = ENDS.split(trunk)

    if len(ends) == 2:
        backwards = None
        if len(stop_names) > 1:
            forward = _shared(ends[0], stop_names[0]) + _shared(ends[1], stop_names[-1])
            backward = _shared(ends[1], stop_names[0]) + _shared(ends[0], stop_names[-1])
            if forward != backward:
                backwards = backward > forward
        if backwards is None and headsign.strip():
            sign = VIA.sub('', headsign)
            forward, backward = _shared(ends[1], sign), _shared(ends[0], sign)
            if forward != backward:
                backwards = backward > forward
        if backwards is None:
            backwards = index == 1
        origin, destination = (ends[1], ends[0]) if backwards else (ends[0], ends[1])
        return origin.strip(), destination.strip(), via.group(1) if via else ''

    if len(stop_names) > 1:
        return stop_names[0], stop_names[-1], ''

    if headsign.strip():
        parts = re.split(r'\s*[-–—]\s*', headsign.strip())
        return (parts[0], parts[-1], '') if len(parts) > 1 else ('', headsign.strip(), '')
    return '', '', ''


def _rows(archive, name):
    with archive.open(name) as fh:
        yield from csv.DictReader(io.TextIOWrapper(fh, 'utf-8-sig'))


class Catalog:
    def __init__(self, feed_id, routes, stop_names, stop_places=None):
        self.feed_id = feed_id
        self.routes = routes                  # route_id -> Route
        self.stop_names = stop_names          # stop_id -> name
        self.stop_places = stop_places or {}  # stop_id -> (lon, lat) of the pole
        self._by_id = {key(r.id): r for r in routes.values()}
        self._by_name = {}
        for route in routes.values():
            for name in (route.code, route.name):
                # First writer wins: two routes sharing a name is a data error,
                # and this at least keeps which one a rider gets stable.
                if name and key(name) not in self._by_name:
                    self._by_name[key(name)] = route

    def match(self, live_route_id):
        """The route a live report names, by id or by the code riders read."""
        if not live_route_id:
            return None
        wanted = key(live_route_id)
        hit = self._by_id.get(wanted) or self._by_name.get(wanted)
        if hit:
            return hit
        stripped = without_direction(live_route_id)
        if stripped == wanted:
            return None
        return self._by_id.get(stripped) or self._by_name.get(stripped)

    @classmethod
    def read(cls, feed_id, data, network):
        archive = zipfile.ZipFile(io.BytesIO(data))
        names = set(archive.namelist())

        stop_names, stop_places = {}, {}
        if 'stops.txt' in names:
            for row in _rows(archive, 'stops.txt'):
                stop_names[row['stop_id']] = ' '.join((row.get('stop_name') or '').split())
                if row.get('stop_lon') and row.get('stop_lat'):
                    stop_places[row['stop_id']] = (float(row['stop_lon']), float(row['stop_lat']))

        shapes_used = {}  # (route, direction) -> Counter of shape ids
        headsigns = {}    # (route, direction, shape) -> Counter of headsigns
        for row in _rows(archive, 'trips.txt'):
            route_id, direction = row['route_id'], row.get('direction_id') or ''
            shape_id = row.get('shape_id') or ''
            if shape_id not in network.patterns:
                continue
            shapes_used.setdefault((route_id, direction), Counter())[shape_id] += 1
            sign = ' '.join((row.get('trip_headsign') or '').split())
            if sign:
                headsigns.setdefault((route_id, direction, shape_id), Counter())[sign] += 1

        # routes.txt is required by GTFS; without one, each route is known by its id.
        route_rows = (_rows(archive, 'routes.txt') if 'routes.txt' in names
                      else ({'route_id': r} for r in sorted({r for r, _ in shapes_used})))
        routes = {}
        for row in route_rows:
            route_id = row['route_id']
            short = ' '.join((row.get('route_short_name') or '').split())
            long_name = ' '.join((row.get('route_long_name') or '').split())
            code = short or long_name or route_id
            name = long_name if long_name and key(long_name) != key(code) else ''

            directions = []
            wanted = sorted(d for (r, d) in shapes_used if r == route_id)
            for index, direction in enumerate(wanted):
                counts = shapes_used[(route_id, direction)]
                shape_id = max(counts, key=lambda s: (counts[s], network.patterns[s].shape.length))
                pattern = network.patterns[shape_id]
                signs = headsigns.get((route_id, direction, shape_id))
                headsign = signs.most_common(1)[0][0] if signs else ''
                stops = [stop_names.get(s, '') for s in pattern.stop_ids]
                origin, destination, via = _ends(name, stops, headsign, index)
                directions.append(Direction(direction, pattern, headsign, origin, destination, via))

            routes[route_id] = Route(feed_id, route_id, code, name, tuple(directions))
        return cls(feed_id, routes, stop_names, stop_places)
