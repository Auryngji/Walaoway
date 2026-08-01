/**
 * The stops a route calls at, drawn on the line.
 *
 * Stops and buses wear the same badge — orange in a white ring — and size
 * does the telling: a stop is a bead, a bus is bigger, haloed, and moving.
 *
 * No names on the map: a busy route has dozens of stops, and that many labels
 * along one line is a wall of text in the shape of a route. The panel lists
 * them instead.
 *
 * Its own file rather than a third of map/buses.js: a stop does not report,
 * does not fade, and is there when the last bus has gone home.
 */

import { ROUTE_COLOR, ROUTE_CORE_COLOR } from '../config.js';
import { emptyCollection } from '../lib/geo.js';

const SOURCE = 'bus-stops';
const LAYER = 'bus-stop';
const HIT_LAYER = 'bus-stop-hit';

/** The open direction's stops, in the order the bus calls at them. */
let stops = [];

/**
 * Which one the reader picked, as a position in the list rather than a stop id:
 * a loop route calls at the same stop twice, so an id names a place and not a
 * visit — see stopsWithBuses.
 */
let chosen = null;

/**
 * How far along the line its drawing head has got, in metres — or null when
 * nothing is being drawn and every stop is on screen. See revealStops.
 */
let revealed = null;

/**
 * A bead riding the middle of the line, in the app's own language: a stop is
 * a hollow ring — dark centre, lit rim in the line's colour — and the filled
 * glowing thing is a bus. The sheet's rail says the same with its pips.
 *
 * Visible from the zoom a fitted route actually lands on, because a stop
 * nobody can see is a stop that does not exist — it only whispers out at the
 * overview, where the median 400m between stops is a handful of pixels and
 * the beads would fuse into a rope.
 */
export function addStopLayers(map) {
  map.addSource(SOURCE, { type: 'geojson', data: emptyCollection() });

  map.addLayer({
    id: LAYER,
    type: 'circle',
    source: SOURCE,
    paint: {
      'circle-color': '#101114',
      'circle-opacity': ['interpolate', ['linear'], ['zoom'], 11.5, 0, 13, 1],
      'circle-radius': ['interpolate', ['linear'], ['zoom'],
        11.5, 1.6, 13, 3.4, 15, 5, 18, 7.5],
      'circle-stroke-color': ROUTE_CORE_COLOR,
      'circle-stroke-opacity': ['interpolate', ['linear'], ['zoom'], 11.5, 0, 13, 0.95],
      'circle-stroke-width': ['interpolate', ['linear'], ['zoom'], 11.5, 1.2, 14, 2, 18, 2.6]
    }
  });

  chosenRing(map);
  hitTarget(map);
}

/**
 * The one the reader picked, drawn over the top of itself.
 *
 * A second layer rather than a `case` in the first, because it needs full
 * strength at every zoom. Filtered to one feature, so it costs a layer.
 *
 * Still a hollow ring — filling it would call it a bus — just bigger and in
 * the deeper brand orange, the same move the sheet's own pip makes.
 */
function chosenRing(map) {
  map.addLayer({
    id: `${LAYER}-chosen`,
    type: 'circle',
    source: SOURCE,
    filter: ['==', ['get', 'chosen'], 1],
    paint: {
      'circle-color': '#101114',
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 11, 4.5, 14, 6, 18, 8.5],
      'circle-stroke-color': ROUTE_COLOR,
      'circle-stroke-width': 2.6
    }
  });
}

/**
 * An invisible circle over each stop, which is what a tap actually lands on.
 *
 * The same answer map/buses.js gives, for the same reason: the ring is a few
 * pixels across and a fingertip is nearer forty, and at the overview zoom it
 * would mean hitting something you can barely see.
 *
 * A fingertip and no larger — at street zoom the gap between stops is about
 * that, so a wider target would answer for its neighbours.
 */
function hitTarget(map) {
  map.addLayer({
    id: HIT_LAYER,
    type: 'circle',
    source: SOURCE,
    paint: {
      'circle-color': ROUTE_COLOR,
      'circle-opacity': 0,
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 11, 8, 14, 14, 18, 18]
    }
  });
}

/**
 * Whether the line being drawn has reached this stop yet.
 *
 * The same rule the buses follow, off the same head: a route arrives as one
 * gesture, and a mark on road that is not drawn yet is not part of it.
 */
const reached = stop =>
  revealed === null || (Number.isFinite(stop.at) && stop.at <= revealed);

/**
 * A coordinate the map can actually take.
 *
 * stops.txt may leave the position columns out, and such a stop becomes a pair
 * of NaNs upstream rather than being dropped — the panel can still name it. The
 * map cannot: a NaN in a source is not a missing mark but a broken one.
 */
const placeable = spot =>
  Array.isArray(spot) &&
  Number.isFinite(spot[0]) &&
  Number.isFinite(spot[1]);

function paint(map) {
  const source = map.getSource(SOURCE);
  if (!source) return;

  const features = [];

  // Numbered before anything is dropped, so the position a tap reports is the
  // position in the way's stop list and not in whatever survived the filter.
  stops.forEach((stop, index) => {
    // The bead rides the line where the stop could be pulled onto it;
    // lib/gtfs.js decides when that is honest.
    const spot = stop.onLine ?? stop.center;
    if (!placeable(spot) || !reached(stop)) return;

    features.push({
      type: 'Feature',
      // A feature's properties are the only thing a click event hands over, so
      // everything the console needs to find this stop again travels here.
      properties: { name: stop.name, index, chosen: index === chosen ? 1 : 0 },
      geometry: { type: 'Point', coordinates: spot }
    });
  });

  source.setData({ type: 'FeatureCollection', features });
}

/**
 * Show one direction's stops, or none.
 *
 * Handed the way's own list, in its own order. This file does not know which
 * direction is open or what a route is — js/transit.js decides that, the same
 * as it does for the buses.
 *
 * @param {object} map
 * @param {Array<{name: string, center: [number, number], at?: number}>} next
 */
export function setStops(map, next) {
  stops = next ?? [];

  // A different list makes the old position meaningless — position 12 of the
  // other direction is a different corner of the city.
  chosen = null;
  paint(map);
}

/**
 * Mark one stop as chosen, by its position in the list. Null unmarks.
 *
 * The map's half of one selection; the console holds the same number, and
 * js/transit.js sets both.
 *
 * @param {object} map
 * @param {number|null} index into the stop list last given to setStops
 */
export function chooseStop(map, index) {
  chosen = Number.isInteger(index) ? index : null;
  paint(map);
}

/**
 * A tap on a stop.
 *
 * `yieldTo` names the layers that outrank a stop where both are under the
 * finger. Buses and stops both stand on the route line and both take a
 * fingertip-sized target, so on a busy route they overlap constantly, and a tap
 * that hits both has to mean one thing — MapLibre will otherwise fire this and
 * the bus's own handler for the same finger, and the reader gets two answers to
 * one question. Passed in rather than imported, so this file still does not
 * know that buses exist.
 *
 * @param {object} map
 * @param {(stop: {name: string, index: number}) => void} handler
 * @param {{yieldTo?: string[]}} [options]
 */
export function onStopPick(map, handler, { yieldTo = [] } = {}) {
  map.on('click', HIT_LAYER, event => {
    const feature = event.features?.[0];
    if (!feature) return;

    const over = yieldTo.filter(layer => map.getLayer(layer));
    if (over.length && map.queryRenderedFeatures(event.point, { layers: over }).length) return;

    handler(feature.properties);
  });

  map.on('mouseenter', HIT_LAYER, () => { map.getCanvas().style.cursor = 'pointer'; });
  map.on('mouseleave', HIT_LAYER, () => { map.getCanvas().style.cursor = ''; });
}

/**
 * Draw only the stops the route's line has been drawn past. The buses' rule,
 * applied to the other thing on the line; see revealBuses in map/buses.js,
 * which is handed the same head in the same breath.
 *
 * @param {object} map
 * @param {number|null} head metres of line drawn, or null for all of it
 */
export function revealStops(map, head) {
  revealed = head;
  paint(map);
}
