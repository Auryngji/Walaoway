/**
 * Maths for dots on a map.
 *
 * Distances, boxes, and the point a given distance along a line.
 * Nothing here draws anything or goes online. Numbers in, numbers out.
 *
 * Distances treat the earth as flat. Off by under 1% across a city.
 */

/** An empty shape. The map holds one of these before there is a route to show. */
export const emptyCollection = () => ({ type: 'FeatureCollection', features: [] });

/**
 * Finds the smallest box that fits every dot. The map zooms out to it.
 *
 * The box-making tool is handed in rather than taken from the map library.
 * That is what lets this file run without a map.
 */
export function boundsOf(coords, LngLatBounds) {
  return coords.reduce((b, c) => b.extend(c), new LngLatBounds(coords[0], coords[0]));
}

/** Metres in 1 degree going north. Always this number. */
const M_PER_DEG = 111320;

/**
 * How much a degree going east shrinks the further from the equator you are.
 *
 * The full 111320 metres at the equator, nothing at all at the pole, where
 * all the up-and-down lines meet.
 */
const lngScale = lat => Math.cos(lat * Math.PI / 180);

/**
 * Straight-line distance between two dots, in metres.
 *
 * Measures how far east-west, then how far north-south, then takes the long
 * side of that triangle. Same a² + b² = c² as school.
 */
function metresBetween([alng, alat], [blng, blat]) {
  const dy = (blat - alat) * M_PER_DEG;
  const dx = (blng - alng) * M_PER_DEG * lngScale((alat + blat) / 2);
  return Math.hypot(dx, dy);
}

/**
 * How far along a line each of its points sits, in metres.
 *
 * Worked out once per line and kept: a bus route is up to 700 points, and
 * finding a place along it is then a binary search rather than a walk.
 */
export function measureLine(line) {
  const along = new Float64Array(line.length);
  for (let i = 1; i < line.length; i++) {
    along[i] = along[i - 1] + metresBetween(line[i - 1], line[i]);
  }
  return along;
}

/**
 * The coordinate a given number of metres along the line.
 *
 * Past either end it gives back that end rather than extrapolating into the
 * sea: a line has a length, and a request for more of it than exists is
 * answered with where it stops.
 */
export function pointAt(line, along, at) {
  const total = along[along.length - 1];
  if (!(at > 0)) return line[0];
  if (at >= total) return line[line.length - 1];

  let lo = 0;
  let hi = along.length - 1;
  while (hi - lo > 1) {
    const mid = (lo + hi) >> 1;
    if (along[mid] <= at) lo = mid;
    else hi = mid;
  }

  const span = along[hi] - along[lo];
  const t = span > 0 ? (at - along[lo]) / span : 0;

  return [
    line[lo][0] + (line[hi][0] - line[lo][0]) * t,
    line[lo][1] + (line[hi][1] - line[lo][1]) * t
  ];
}

/**
 * Whether a box holds a point. `box` is [west, south, east, north].
 *
 * Used to work out which bus network the map is looking at, so nobody has to
 * be asked. No dateline handling, because the two boxes it is asked about are
 * both in Malaysia and a general answer would be untested code.
 */
export const inBox = ([west, south, east, north], [lng, lat]) =>
  lng >= west && lng <= east && lat >= south && lat <= north;
