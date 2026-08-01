import { prefersReducedMotion } from '../motion.js';
import { emptyCollection } from '../lib/geo.js';
import { animate } from './animate.js';

/**
 * Where the browser says you are.
 *
 * A map layer rather than a DOM marker: a marker is positioned by a transform
 * the browser writes each frame, and under `setProjection({ type: 'globe' })`
 * that stops agreeing with the projection the streets are drawn by, so the
 * mark slides off the road it stands on.
 *
 * White, deliberately: orange is the buses' colour and standing somewhere is
 * not one of them.
 */
const SOURCE = 'here';
const HALO = 'here-halo';
const CORE = 'here-core';

const CORE_RADIUS = 5;
const HALO_RADIUS = 9;

/** How far the ripple reaches, and how long it takes to get there. */
const PULSE_RADIUS = 26;
const PULSE_MS = 900;
const HALO_OPACITY = 0.14;
const PULSE_OPACITY = 0.34;


/**
 * Build the layers, empty. Called once from the style.load handler beside
 * addRouteLayers, for the same reason: a source cannot be added to a style that
 * has not arrived, and doing it here means showHere is only ever setData.
 */
export function addHereLayer(map) {
  map.addSource(SOURCE, { type: 'geojson', data: emptyCollection() });

  map.addLayer({
    id: HALO,
    type: 'circle',
    source: SOURCE,
    paint: {
      'circle-radius': HALO_RADIUS,
      'circle-color': '#ffffff',
      'circle-opacity': HALO_OPACITY,
      'circle-blur': 0.6
    }
  });

  // A dark rim, because a white disc on a grey road is only obvious until the
  // road is a pale one. The stroke costs nothing and it is what keeps the dot
  // legible over a motorway casing.
  map.addLayer({
    id: CORE,
    type: 'circle',
    source: SOURCE,
    paint: {
      'circle-radius': CORE_RADIUS,
      'circle-color': '#ffffff',
      'circle-stroke-width': 1.5,
      'circle-stroke-color': 'rgba(0, 0, 0, 0.55)'
    }
  });
}

/** Stops the pulse that is running, if one is. */
let stop = null;

/**
 * Put the dot at a position, and say so.
 *
 * @param {object} map
 * @param {[number, number]} lngLat
 */
export function showHere(map, lngLat) {
  const source = map.getSource(SOURCE);
  if (!source) return;

  source.setData({ type: 'Point', coordinates: lngLat });
  pulse(map);
}

/**
 * One ripple out of the dot when a fix lands. A point that appears in silence
 * on a map already covered in points is easy to miss, and finding it is the
 * entire reason anybody presses Locate.
 */
function pulse(map) {
  stop?.();
  stop = null;

  if (!map.getLayer(HALO) || prefersReducedMotion()) return;

  stop = animate({
    ms: PULSE_MS,
    alive: () => Boolean(map.getLayer(HALO)),
    frame: eased => {
      map.setPaintProperty(HALO, 'circle-radius',
        HALO_RADIUS + (PULSE_RADIUS - HALO_RADIUS) * eased);
      map.setPaintProperty(HALO, 'circle-opacity',
        PULSE_OPACITY + (HALO_OPACITY - PULSE_OPACITY) * eased);
    },
    settle: () => {
      map.setPaintProperty(HALO, 'circle-radius', HALO_RADIUS);
      map.setPaintProperty(HALO, 'circle-opacity', HALO_OPACITY);
    }
  });
}
