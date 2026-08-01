"""Where the buses run: each shape measured, and the stops placed along it.

Read from the same static archive as the service hours. For every shape, one
trip that uses it gives the stops in order (the first such trip in trips.txt,
which is also the one the old recorder used, so its segment numbers still
mean the same stops). Each stop is placed at its distance along the shape.

Placement keeps the stops in order. Loops are the norm here, not the
exception: most MRT feeder trips start and end at the same stop. Placing each
stop at the nearest point of the whole shape, as the old recorder did, puts a
loop's last stop back at its start (388 stops out of order across the three
feeds on 29 Sep 2026). Placing them greedily one after another fails the other
way: on Rapid KL's T728 the first stop also sits beside a pass 1.4 km in, and
taking it strands every stop after it.

So every close pass of the shape by each stop is a candidate, and the stops
are placed together: the choice that keeps the most stops in order, and among
those the one closest to the line. A stop no order-keeping choice can place is
left unplaced.
"""

import bisect
import csv
import io
import math
import zipfile
from dataclasses import dataclass

M_PER_DEG = 111_320.0


@dataclass(frozen=True)
class Shape:
    id: str
    line: tuple  # ((lon, lat), ...)
    cum: tuple   # metres along the line at each point

    @property
    def length(self):
        return self.cum[-1]


@dataclass(frozen=True)
class Pattern:
    """A shape and the stops one of its trips calls at."""
    shape: Shape
    route_id: str
    direction: str
    stop_ids: tuple
    stop_at: tuple  # metres along the shape per stop, or None where it could not be placed


@dataclass(frozen=True)
class Located:
    along: float  # metres along the shape
    off: float    # metres from it


def measure(line):
    cum = [0.0]
    for (alon, alat), (blon, blat) in zip(line, line[1:]):
        kx = math.cos(math.radians((alat + blat) / 2)) * M_PER_DEG
        cum.append(cum[-1] + math.hypot((blon - alon) * kx, (blat - alat) * M_PER_DEG))
    return tuple(cum)


def _project(shape, i, lon, lat, start=0.0, end=math.inf):
    """
    Nearest point of segment i (points i-1..i) to (lon, lat), kept between
    `start` and `end` metres along the shape: (along, off).
    """
    kx = math.cos(math.radians(lat)) * M_PER_DEG
    (alon, alat), (blon, blat) = shape.line[i - 1], shape.line[i]
    ax, ay = (alon - lon) * kx, (alat - lat) * M_PER_DEG
    bx, by = (blon - lon) * kx, (blat - lat) * M_PER_DEG
    dx, dy = bx - ax, by - ay
    length2 = dx * dx + dy * dy
    t = 0.0 if length2 == 0 else max(0.0, min(1.0, -(ax * dx + ay * dy) / length2))

    run = shape.cum[i] - shape.cum[i - 1]
    if run > 0:
        low = max(0.0, (start - shape.cum[i - 1]) / run)
        high = min(1.0, (end - shape.cum[i - 1]) / run)
        t = min(max(t, low), high)

    return shape.cum[i - 1] + t * run, math.hypot(ax + t * dx, ay + t * dy)


def locate(shape, lon, lat, start=0.0, end=math.inf):
    """The nearest point of the shape between `start` and `end` metres along it."""
    best = None
    for i in range(1, len(shape.line)):
        if shape.cum[i] < start or shape.cum[i - 1] > end:
            continue
        along, off = _project(shape, i, lon, lat, start, end)
        if best is None or off < best.off:
            best = Located(along, off)
    return best


def bearing_at(shape, along):
    """The line's own compass bearing at a distance along it, in degrees."""
    i = min(max(bisect.bisect_left(shape.cum, along), 1), len(shape.line) - 1)
    # A repeated point has no direction; look ahead, then behind, for one that does.
    for j in list(range(i, len(shape.line))) + list(range(i - 1, 0, -1)):
        (alon, alat), (blon, blat) = shape.line[j - 1], shape.line[j]
        dx = (blon - alon) * math.cos(math.radians((alat + blat) / 2))
        dy = blat - alat
        if dx or dy:
            return math.degrees(math.atan2(dx, dy)) % 360
    return None


def passes(shape, lon, lat, within):
    """
    Every time the shape comes within `within` metres of a point: the nearest
    point of each run of segments that stays that close.
    """
    found = []
    run = None
    for i in range(1, len(shape.line)):
        along, off = _project(shape, i, lon, lat)
        if off <= within:
            if run is None or off < run.off:
                run = Located(along, off)
        elif run is not None:
            found.append(run)
            run = None
    if run is not None:
        found.append(run)
    return found


def _rows(archive, name):
    with archive.open(name) as fh:
        yield from csv.DictReader(io.TextIOWrapper(fh, 'utf-8-sig'))


class Network:
    def __init__(self, trips, patterns):
        self.trips = trips        # trip_id -> (route_id, direction, shape_id)
        self.patterns = patterns  # shape_id -> Pattern

    def pattern_of_trip(self, trip_id):
        trip = self.trips.get(trip_id)
        return self.patterns.get(trip[2]) if trip else None

    @classmethod
    def read(cls, data, off_route_m):
        archive = zipfile.ZipFile(io.BytesIO(data))
        names = set(archive.namelist())
        if 'shapes.txt' not in names:
            return cls({}, {})

        points = {}
        for row in _rows(archive, 'shapes.txt'):
            points.setdefault(row['shape_id'], []).append(
                (float(row['shape_pt_sequence']), float(row['shape_pt_lon']), float(row['shape_pt_lat'])))
        shapes = {}
        for shape_id, rows in points.items():
            rows.sort()
            line = tuple((lon, lat) for _, lon, lat in rows)
            if len(line) >= 2:
                shapes[shape_id] = Shape(shape_id, line, measure(line))

        trips = {}
        first_trip = {}
        for row in _rows(archive, 'trips.txt'):
            shape_id = row.get('shape_id') or ''
            if not shape_id:
                continue
            trips[row['trip_id']] = (row['route_id'], row.get('direction_id') or '', shape_id)
            first_trip.setdefault(shape_id, row['trip_id'])

        stop_places = {}
        if 'stops.txt' in names:
            for row in _rows(archive, 'stops.txt'):
                if row.get('stop_lon') and row.get('stop_lat'):
                    stop_places[row['stop_id']] = (float(row['stop_lon']), float(row['stop_lat']))

        wanted = {trip_id: shape_id for shape_id, trip_id in first_trip.items()}
        calls = {}
        if 'stop_times.txt' in names:
            for row in _rows(archive, 'stop_times.txt'):
                shape_id = wanted.get(row['trip_id'])
                if shape_id is not None:
                    calls.setdefault(shape_id, []).append((int(float(row.get('stop_sequence') or 0)), row['stop_id']))

        patterns = {}
        for shape_id, trip_id in first_trip.items():
            shape = shapes.get(shape_id)
            if shape is None:
                continue
            stop_ids = tuple(stop_id for _, stop_id in sorted(calls.get(shape_id, [])))
            route_id, direction, _ = trips[trip_id]
            patterns[shape_id] = Pattern(shape, route_id, direction, stop_ids,
                                         _place(shape, stop_ids, stop_places, off_route_m))
        return cls(trips, patterns)


def _place(shape, stop_ids, stop_places, within):
    """
    Distance along the shape for each stop, in order, or None.

    The longest chain of (stop, pass) choices whose distances never go down,
    ties broken by the smaller total distance from the line. Stops number in
    the tens and passes per stop in the ones, so the plain quadratic search is
    instant.
    """
    options = []
    for stop_id in stop_ids:
        spot = stop_places.get(stop_id)
        options.append(passes(shape, spot[0], spot[1], within) if spot else [])

    # best[(i, k)] = (stops placed, total offset, previous (i, k)) for chains
    # that end with stop i at its k-th pass.
    best = {}
    for i, choices in enumerate(options):
        for k, here in enumerate(choices):
            chain = (1, here.off, None)
            for (j, m), (count, offset, _) in best.items():
                if j < i and options[j][m].along <= here.along:
                    longer = (count + 1, offset + here.off, (j, m))
                    if (longer[0], -longer[1]) > (chain[0], -chain[1]):
                        chain = longer
            best[(i, k)] = chain

    placed = [None] * len(stop_ids)
    if best:
        end = max(best, key=lambda key: (best[key][0], -best[key][1]))
        while end is not None:
            i, k = end
            placed[i] = options[i][k].along
            end = best[end][2]
    return tuple(placed)
