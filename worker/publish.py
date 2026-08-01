"""The files the phones read: small, static, written whole.

Everything lives under public/v1/ in the data dir, for Caddy to serve as it is:

  status.json                    each feed's state and freshness; the heartbeat
  regions.json                   regions, their routes and directions, the
                                 attribution, display settings; changes daily
  static/{hash}.json             one direction's line and stops, named by a
                                 hash of its content so it can be cached forever
  {region}/summary.json          each route's live bus count, for the route list
  {region}/routes/{route}.json   one route: its buses, and every stop's arrivals

A file is written to a temporary name and renamed into place, so a phone never
reads half of one. Coordinates are rounded to 5 decimals (about a metre).
The format is documented with each writer below.
"""

import hashlib
import json
import os
import re

from worker import __version__
from worker.catalog import code_order
from worker.network import locate
from worker.predict import HEADWAY

SAFE = re.compile(r'[^A-Za-z0-9_.-]')


def write_json(path, value):
    """Write `value` as compact JSON, atomically."""
    os.makedirs(os.path.dirname(path), exist_ok=True)
    data = json.dumps(value, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
    temporary = f'{path}.{os.getpid()}.tmp'
    with open(temporary, 'wb') as fh:
        fh.write(data)
    os.replace(temporary, path)
    return len(data)


def file_id(value):
    return SAFE.sub('_', value)


def _r(value, places):
    return None if value is None else round(value, places)


class Publisher:
    def __init__(self, config, directory):
        self.config = config
        self.directory = directory
        self.geometry = {}  # (feed, route, direction) -> static path

    def path(self, *parts):
        return os.path.join(self.directory, *parts)

    # ── status.json ───────────────────────────────────────────────────────

    def status(self, feeds, now):
        """{generated_at, worker_version, feeds: {id: {state, reason, last_success_at, ...}}}"""
        return write_json(self.path('status.json'), {
            'generated_at': round(now),
            'worker_version': __version__,
            'feeds': feeds,
        })

    # ── regions.json and the static geometry ──────────────────────────────

    def regions(self, catalogs, now):
        """
        Write every direction's line and stops as a hashed static file, then
        regions.json pointing at them. Files no longer pointed at by this or the
        previous regions.json are removed.
        """
        previous = self._referenced()
        cfg = self.config
        regions = []
        geometry = {}
        for region in cfg.regions:
            routes = []
            for feed_id in region.feeds:
                catalog = catalogs.get(feed_id)
                if catalog is None:
                    continue
                for route in catalog.routes.values():
                    directions = []
                    for direction in route.directions:
                        ref = self._static(catalog, direction)
                        geometry[(feed_id, route.id, direction.id)] = ref
                        directions.append({
                            'direction_id': direction.id, 'headsign': direction.headsign,
                            'origin': direction.origin, 'destination': direction.destination,
                            'via': direction.via, 'geometry': ref,
                        })
                    routes.append({'id': route.id, 'code': route.code, 'name': route.name,
                                   'feed': feed_id, 'directions': directions})
            routes.sort(key=lambda r: code_order(r['code']))
            regions.append({
                'id': region.id, 'name': region.name, 'bounds': list(region.bounds),
                'center': [round(v, 5) for v in region.center],
                'feeds': [{'id': f, 'name': cfg.feeds[f].name if f in cfg.feeds else f} for f in region.feeds],
                'routes': routes,
            })

        write_json(self.path('regions.json'), {
            'generated_at': round(now),
            'worker_version': __version__,
            'attribution': cfg.attribution,
            'display': {
                'fade_half_life_s': cfg.vehicles.fade_half_life_s,
                'fade_floor': cfg.vehicles.fade_floor,
                'hide_after_s': cfg.vehicles.hide_after_s,
                'max_eta_min': cfg.prediction.max_eta_min,
            },
            'regions': regions,
        })
        self.geometry = geometry

        keep = set(geometry.values()) | previous
        folder = self.path('static')
        for name in os.listdir(folder) if os.path.isdir(folder) else []:
            if f'static/{name}' not in keep:
                os.remove(os.path.join(folder, name))

    def _referenced(self):
        try:
            with open(self.path('regions.json'), encoding='utf-8') as fh:
                held = json.load(fh)
        except (OSError, ValueError):
            return set()
        return {d['geometry'] for region in held.get('regions', []) for route in region.get('routes', [])
                for d in route.get('directions', []) if d.get('geometry')}

    def _static(self, catalog, direction):
        """
        {line: [[lon, lat]...], stops: [{stop_id, name, lat, lon, dist_along_m}]}

        lat and lon are the pole; dist_along_m is where it sits along the line,
        or null for a stop that could not be placed on it.
        """
        pattern = direction.pattern
        value = {
            'line': [[round(lon, 5), round(lat, 5)] for lon, lat in pattern.shape.line],
            'stops': [],
        }
        for stop_id, at in zip(pattern.stop_ids, pattern.stop_at):
            spot = catalog.stop_places.get(stop_id)
            value['stops'].append({
                'stop_id': stop_id, 'name': catalog.stop_names.get(stop_id, ''),
                'lat': _r(spot[1], 5) if spot else None, 'lon': _r(spot[0], 5) if spot else None,
                'dist_along_m': _r(at, 1),
            })
        data = json.dumps(value, separators=(',', ':'), ensure_ascii=False).encode('utf-8')
        name = f'static/{hashlib.sha256(data).hexdigest()[:16]}.json'
        if not os.path.exists(self.path(*name.split('/'))):
            write_json(self.path(*name.split('/')), value)
        return name

    # ── A region's live files ─────────────────────────────────────────────

    def region(self, region, catalogs, matches, boards, feed_states, now):
        """
        Write {region}/summary.json and one file per route with anything to
        show. `matches` is {feed: [Match]}, already limited to buses young
        enough to show; `boards` is {(feed, route_id, direction_id): [[Arrival]]}.
        """
        written = set()
        summary = []
        max_eta_s = self.config.prediction.max_eta_min * 60

        for feed_id in region.feeds:
            catalog = catalogs.get(feed_id)
            feed_matches = matches.get(feed_id, [])
            state = feed_states.get(feed_id, {}).get('state')

            by_route = {}
            unlisted = {}
            for m in feed_matches:
                if m.route is not None:
                    by_route.setdefault(m.route.id, []).append(m)
                else:
                    code = (m.vehicle.route_id or '').strip() or '?'
                    unlisted.setdefault(code, []).append(m)

            for route in (catalog.routes.values() if catalog else []):
                route_matches = by_route.get(route.id, [])
                directions, scheduled = [], False
                for direction in route.directions:
                    board = boards.get((feed_id, route.id, direction.id), [])
                    scheduled |= any(a.type == 'scheduled' for stop in board for a in stop)
                    directions.append(self._direction(feed_id, catalog, route, direction, route_matches,
                                                      board, now, max_eta_s))
                unplaced = [self._vehicle(m, None, now) for m in route_matches if m.direction is None]
                if not route_matches and not scheduled:
                    continue
                name = f'{file_id(route.id)}.json'
                write_json(self.path(region.id, 'routes', name), {
                    'generated_at': round(now), 'feed_state': state, 'attribution': self.config.attribution,
                    'route': {'id': route.id, 'code': route.code, 'name': route.name, 'feed': feed_id},
                    'directions': directions, 'unplaced_vehicles': unplaced,
                })
                written.add(name)
                summary.append({'id': route.id, 'code': route.code, 'feed': feed_id,
                                'vehicles': len(route_matches), 'scheduled': scheduled, 'unlisted': False})

            # Buses on routes the timetable does not have: shown where they
            # are, with the code they report, and no line or stops.
            for code, route_matches in unlisted.items():
                route_id = f'unlisted-{code}'
                name = f'{file_id(route_id)}.json'
                write_json(self.path(region.id, 'routes', name), {
                    'generated_at': round(now), 'feed_state': state, 'attribution': self.config.attribution,
                    'route': {'id': route_id, 'code': code, 'name': '', 'feed': feed_id},
                    'directions': [],
                    'unplaced_vehicles': [self._vehicle(m, None, now) for m in route_matches],
                })
                written.add(name)
                summary.append({'id': route_id, 'code': code, 'feed': feed_id,
                                'vehicles': len(route_matches), 'scheduled': False, 'unlisted': True})

        summary.sort(key=lambda r: code_order(r['code']))
        write_json(self.path(region.id, 'summary.json'), {
            'generated_at': round(now), 'region': region.id,
            'feeds': {feed_id: feed_states.get(feed_id, {}) for feed_id in region.feeds},
            'routes': summary,
        })

        # A route with nothing to show any more loses its file.
        folder = self.path(region.id, 'routes')
        for name in os.listdir(folder) if os.path.isdir(folder) else []:
            if name.endswith('.json') and name not in written:
                os.remove(os.path.join(folder, name))
        return len(written)

    def _direction(self, feed_id, catalog, route, direction, route_matches, board, now, max_eta_s):
        """{direction_id, headsign, destination, geometry, vehicles: [...], stops: [{stop_id, name, eta: [...]}]}"""
        vehicles = [self._vehicle(m, direction, now) for m in route_matches if m.direction is direction]
        stops = []
        for j, stop_id in enumerate(direction.pattern.stop_ids):
            eta = []
            for a in (board[j] if j < len(board) else []):
                if a.basis == HEADWAY:
                    eta.append({'vehicle_id': None, 'type': a.type, 'basis': a.basis,
                                'headway_min': round(a.headway_s / 60)})
                    continue
                if a.at - now > max_eta_s:
                    continue
                eta.append({'vehicle_id': a.vehicle_id, 'minutes': max(0, round((a.at - now) / 60)),
                            'type': a.type, 'basis': a.basis})
            stops.append({'stop_id': stop_id, 'name': catalog.stop_names.get(stop_id, ''), 'eta': eta})
        return {
            'direction_id': direction.id, 'headsign': direction.headsign,
            'destination': direction.destination,
            'geometry': self.geometry.get((feed_id, route.id, direction.id)),
            'vehicles': vehicles, 'stops': stops,
        }

    def _vehicle(self, m, direction, now):
        """{id, plate, lat, lon, bearing, dist_along_m, speed_mps, data_age_s, matched_by}"""
        bus = m.vehicle
        along = None
        if direction is not None and m.placed:
            if m.pattern is direction.pattern:
                along = m.along
            else:
                hit = locate(direction.pattern.shape, bus.lon, bus.lat)
                along = hit.along if hit and hit.off <= self.config.vehicles.off_route_m else None
        return {
            'id': bus.vehicle_id, 'plate': bus.plate,
            'lat': round(bus.lat, 5), 'lon': round(bus.lon, 5),
            'bearing': _r(m.heading, 0), 'dist_along_m': _r(along, 1), 'speed_mps': _r(m.speed_mps, 1),
            'data_age_s': max(0, round(now - bus.position_timestamp)) if bus.position_timestamp else None,
            'matched_by': m.matched_by,
        }
