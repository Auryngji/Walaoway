/**
 * The worker's files, turned into what the panel and the map draw.
 *
 * The server does the work the browser used to: it reads the timetable, puts
 * each bus on its route and direction, and works out the arrivals. What is left
 * here is reading its answers into the same shapes the screen already knew —
 * routes, their ways, stops along a line, buses between them.
 *
 * Objects in, objects out. Nothing here fetches, touches the page or reads a
 * clock; every time is handed in.
 */

import { measureLine, pointAt } from './geo.js';

/**
 * Sort route codes the way a person reads them.
 *
 * Plain string order puts 100 before 11, so the 12 lands between the 119 and
 * the 120. Letters and the number that follows are compared separately.
 */
export function byCode(a, b) {
  const split = code => {
    const parts = /^([A-Za-z]*)(\d*)(.*)$/.exec(code) ?? [];
    return [parts[1] ?? '', parts[2] ? Number(parts[2]) : Infinity, parts[3] ?? ''];
  };

  const [aLetters, aNumber, aRest] = split(a.code);
  const [bLetters, bNumber, bRest] = split(b.code);

  return aLetters.localeCompare(bLetters)
    || aNumber - bNumber
    || aRest.localeCompare(bRest)
    || a.code.localeCompare(b.code);
}

/**
 * regions.json as the app uses it: each region with the box that both detects
 * it and frames it, the feeds that serve it, and its routes.
 *
 * @param {object} file regions.json
 * @returns {{regions: object[], display: object, attribution: string}}
 */
export function readRegions(file) {
  const regions = (file?.regions ?? []).map(region => ({
    id: region.id,
    name: region.name,
    box: region.bounds,
    feeds: region.feeds ?? [],
    routes: (region.routes ?? []).map(route => ({
      id: route.id,
      code: route.code,
      name: route.name ?? '',
      feed: route.feed,
      unlisted: false,
      count: 0,
      scheduled: false,
      ways: (route.directions ?? []).map(emptyWay),
      live: []
    }))
  }));

  return { regions, display: file?.display ?? {}, attribution: file?.attribution ?? '' };
}

/** A direction before its line and stops have been fetched. */
const emptyWay = direction => ({
  id: direction.direction_id,
  headsign: direction.headsign ?? '',
  from: direction.origin ?? '',
  to: direction.destination ?? '',
  via: direction.via ?? '',
  geometry: direction.geometry ?? null,
  line: [],
  measured: null,
  stops: []
});

/**
 * The route list as it should be shown: every route the timetable knows, each
 * with how many buses are on it now, and the routes buses report that the
 * timetable does not have.
 *
 * Routes carrying buses sort to the top: "which of these is running" is what a
 * live map is being asked. The rest follow in the order a rider reads codes.
 *
 * @param {object} region from readRegions()
 * @param {object|null} summary {region}/summary.json, or null before it lands
 */
export function routeList(region, summary) {
  const said = new Map((summary?.routes ?? []).map(row => [row.id, row]));

  const listed = (region?.routes ?? []).map(route => {
    const row = said.get(route.id);
    return { ...route, count: row?.vehicles ?? 0, scheduled: !!row?.scheduled };
  });

  // A route only in the live feed still gets a row: no line, no long name, and
  // carrying passengers right now.
  const known = new Set(listed.map(route => route.id));
  const unlisted = (summary?.routes ?? [])
    .filter(row => row.unlisted && !known.has(row.id))
    .map(row => ({
      id: row.id, code: row.code, name: '', feed: row.feed, unlisted: true,
      count: row.vehicles ?? 0, scheduled: false, ways: [], live: []
    }));

  return [...listed, ...unlisted]
    .sort((a, b) => (b.count > 0) - (a.count > 0) || byCode(a, b));
}

/**
 * Each feed of a region that is not giving live data, in the words a banner
 * needs: which network, and whether the timetable is standing in.
 *
 * @param {object} region from readRegions()
 * @param {object|null} summary {region}/summary.json
 * @returns {Array<{id: string, name: string, state: string}>}
 */
export function troubledFeeds(region, summary) {
  return (region?.feeds ?? [])
    .map(feed => ({ id: feed.id, name: feed.name, state: summary?.feeds?.[feed.id]?.state }))
    .filter(feed => feed.state === 'down' || feed.state === 'degraded');
}

/**
 * One bus as the map and the list draw it.
 *
 * `reportedAt` is when the bus said it was here, which is what tells a new
 * report from the same one fetched again. `onLine` and `heading` exist only for
 * a bus the server placed on this direction's line: one on a diversion is
 * drawn where it truly is, and pointed nowhere.
 */
function bus(vehicle, wayIndex, way, generatedAt) {
  const along = Number.isFinite(vehicle.dist_along_m) ? vehicle.dist_along_m : undefined;
  const riding = along !== undefined && way?.measured;

  return {
    id: vehicle.id,
    plate: vehicle.plate || vehicle.id,
    center: [vehicle.lon, vehicle.lat],
    way: wayIndex,
    along,
    onLine: riding ? pointAt(way.line, way.measured, along) : undefined,
    heading: riding && Number.isFinite(vehicle.bearing) ? vehicle.bearing : undefined,
    // Along the line, measured by the server, in the unit the label prints.
    speed: Number.isFinite(vehicle.speed_mps) ? vehicle.speed_mps * 3.6 : undefined,
    speedMps: Number.isFinite(vehicle.speed_mps) ? vehicle.speed_mps : undefined,
    reportedAt: Number.isFinite(vehicle.data_age_s) ? generatedAt - vehicle.data_age_s : generatedAt
  };
}

/**
 * The open route: its ways with their lines and stops, and its buses.
 *
 * `geometry` maps each direction's geometry name to its static file. A
 * direction whose file has not arrived yet still lists its stops by name, from
 * the route file, and gets its line when the file lands.
 *
 * A route with nothing to show has no file at all (`file` is null). It is
 * still a route: its line and stops come from the geometry alone, every wait
 * a dash.
 *
 * @param {object} listed the route's row from routeList()
 * @param {object|null} file {region}/routes/{id}.json
 * @param {Map<string, object>} geometry static files by name
 */
export function openRoute(listed, file, geometry) {
  const directions = file?.directions?.length
    ? file.directions
    : (listed?.ways ?? []).map(way => ({
        direction_id: way.id,
        headsign: way.headsign,
        destination: way.to,
        geometry: way.geometry,
        vehicles: [],
        stops: (geometry?.get(way.geometry)?.stops ?? [])
          .map(stop => ({ stop_id: stop.stop_id, name: stop.name, eta: [] }))
      }));

  const ways = directions.map((direction, index) => {
    const known = listed?.ways?.find(way => way.id === direction.direction_id) ?? listed?.ways?.[index];
    const shape = geometry?.get(direction.geometry) ?? null;
    const line = shape?.line ?? [];
    const measured = line.length > 1 ? measureLine(line) : null;

    const stops = (direction.stops ?? []).map((stop, position) => {
      const drawn = shape?.stops?.[position];
      const at = Number.isFinite(drawn?.dist_along_m) ? drawn.dist_along_m : undefined;
      const placed = Number.isFinite(drawn?.lon) && Number.isFinite(drawn?.lat);

      return {
        id: stop.stop_id,
        name: stop.name || stop.stop_id,
        // The sentinel map/stops.js expects: a stop with no place is still
        // listed by name, and never drawn.
        center: placed ? [drawn.lon, drawn.lat] : [NaN, NaN],
        at,
        // The bead rides the line; the pole may be a carriageway away.
        onLine: measured && at !== undefined ? pointAt(line, measured, at) : undefined,
        eta: stop.eta ?? []
      };
    });

    return {
      id: direction.direction_id,
      headsign: direction.headsign ?? '',
      from: known?.from ?? '',
      to: direction.destination ?? known?.to ?? '',
      via: known?.via ?? '',
      geometry: direction.geometry ?? null,
      line,
      measured,
      stops
    };
  });

  const generatedAt = file?.generated_at ?? 0;
  const live = [
    ...directions.flatMap((direction, index) =>
      (direction.vehicles ?? []).map(vehicle => bus(vehicle, index, ways[index], generatedAt))),
    ...(file?.unplaced_vehicles ?? []).map(vehicle => bus(vehicle, -1, null, generatedAt))
  ];

  return {
    ...listed,
    code: file?.route?.code ?? listed?.code ?? '',
    name: file?.route?.name ?? listed?.name ?? '',
    feedState: file?.feed_state ?? null,
    generatedAt,
    ways,
    live,
    count: live.length
  };
}

/**
 * The buses running one direction of a route.
 *
 * A bus the server could not put on either line comes back for both: "not on
 * the line" is not "going the other way", and hiding a bus that is plainly on
 * the road would be the list lying about what is out there.
 */
export const busesGoing = (route, way) =>
  (route?.ways?.length ?? 0) < 2
    ? (route?.live ?? [])
    : route.live.filter(item => item.way === way || item.way === -1);

/**
 * One direction's stops with its buses slotted in where they have got to.
 *
 * The question a rider at a stop asks is not "where is the bus" but "how many
 * stops away", so a bus sits between the stop it has passed and the next. A
 * bus with no place along the line goes to the front rather than being
 * dropped. A stop item carries its index, because a loop calls at the same
 * stop twice and the stop's id cannot say which visit is meant.
 *
 * @returns {Array<{kind: 'stop'|'bus', stop?: object, index?: number, bus?: object}>}
 */
export function stopsWithBuses(way, buses) {
  const stops = way?.stops ?? [];
  if (!stops.length) return buses.map(item => ({ kind: 'bus', bus: item }));

  const placed = buses.filter(item => Number.isFinite(item.along))
    .sort((a, b) => a.along - b.along);
  const out = buses.filter(item => !Number.isFinite(item.along))
    .map(item => ({ kind: 'bus', bus: item }));

  let next = 0;
  stops.forEach((stop, index) => {
    // A stop with no position holds no bus back: it keeps its place in the
    // list, but nothing can be said to have reached it.
    while (next < placed.length && Number.isFinite(stop.at) && placed[next].along <= stop.at) {
      out.push({ kind: 'bus', bus: placed[next] });
      next++;
    }
    out.push({ kind: 'stop', stop, index });
  });

  for (; next < placed.length; next++) out.push({ kind: 'bus', bus: placed[next] });
  return out;
}

/**
 * What a stop's wait reads as, from the soonest arrival the server gave it.
 *
 * `kind` is what the number rests on, so the row can look it: `live` is a bus
 * on the road, `scheduled` is the timetable standing in for one, and a
 * timetable that only knows a frequency says so rather than inventing a time.
 *
 * @param {object} stop from openRoute()
 * @returns {{text: string, kind: 'live'|'scheduled'|'none', minutes: number|null, basis: string|null}}
 */
export function wait(stop) {
  const first = stop?.eta?.[0];
  if (!first) return { text: '—', kind: 'none', minutes: null, basis: null };

  const kind = first.type === 'scheduled' ? 'scheduled' : 'live';

  if (Number.isFinite(first.headway_min)) {
    return { text: `every ${first.headway_min} min`, kind, minutes: null, basis: first.basis ?? null };
  }
  if (!Number.isFinite(first.minutes)) return { text: '—', kind: 'none', minutes: null, basis: null };

  return {
    text: first.minutes <= 0 ? 'Due' : `${first.minutes} min`,
    kind,
    minutes: first.minutes,
    basis: first.basis ?? null
  };
}

/** Where one direction starts and finishes, as the server named it. */
export function wayEnds(route, index) {
  const way = route?.ways?.[index];
  return { from: way?.from ?? '', to: way?.to ?? '', via: way?.via ?? '' };
}

/**
 * How many whole minutes old the data on screen is, or null while it is fresh.
 *
 * Under two minutes says nothing: the files are rewritten about once a minute,
 * and a notice that flickers on between polls is noise.
 *
 * @param {number} generatedAt epoch seconds, from the newest file held
 * @param {number} nowS epoch seconds
 */
export function staleMinutes(generatedAt, nowS) {
  if (!Number.isFinite(generatedAt) || generatedAt <= 0) return null;
  const minutes = Math.floor((nowS - generatedAt) / 60);
  return minutes >= 2 ? minutes : null;
}
