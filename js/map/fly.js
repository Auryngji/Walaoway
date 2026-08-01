import { prefersReducedMotion } from '../motion.js';
import { boundsOf } from '../lib/geo.js';
import { maplibregl } from './create.js';
import { easeInOutCubic } from './animate.js';
const PAN_SHARE = 0.37;
const TILE_WAIT_MS = 900;

/**
 * How far may be crossed without climbing, in zoom levels of slack. Each level
 * doubles the ground on screen, so this is a few screenfuls — far enough that
 * neighbouring suburbs still glide, short of where the ground smears.
 */
const SLIDE_LEVELS = 1.6;

/** Keeps both ends of the journey off the edge of the frame while travelling. */
const TRAVEL_MARGIN = 80;


let flightId = 0;

/**
 * Travel to a place, then descend onto it.
 *
 * The offset is where the place should sit relative to the container's middle,
 * in pixels, because the console covers part of it. jumpTo ignores offset and
 * honours only padding, which sticks to the map and would drag every later
 * camera move off centre; a zero-length ease leaves nothing behind.
 *
 * @param {object} map
 * @param {[number, number]} center
 * @param {{zoom: number, duration: number, offset?: [number, number]}} options
 */
export async function flyToPlace(map, center, { zoom, duration, offset = [0, 0] }) {
  const id = ++flightId;

  if (prefersReducedMotion()) {
    map.easeTo({ center, zoom, offset, duration: 0, essential: true });
    return;
  }

  const cruise = travelZoom(map, center);

  // Near enough to cross without leaving the ground.
  if (cruise >= zoom - SLIDE_LEVELS) {
    await move(map, { center, zoom, offset, duration, easing: easeInOutCubic });
    return;
  }

  // Travel centred, take the offset on the way down: a pixel buys a different
  // amount of ground at every altitude, so an offset carried up to travel
  // height stops being a nudge around the console and becomes a journey.
  await move(map, {
    center,
    zoom: cruise,
    duration: Math.round(duration * PAN_SHARE),
    easing: easeInOutCubic
  });
  if (id !== flightId) return;

  await whenTilesReady(map, TILE_WAIT_MS);
  if (id !== flightId) return;

  await move(map, {
    center,
    zoom,
    offset,
    duration: Math.round(duration * (1 - PAN_SHARE)),
    easing: easeInOutCubic
  });
}
/**
 * The altitude to travel at: high enough that both the place being left and
 * the one being flown to are in frame at once.
 *
 * Not whatever zoom the camera is sitting at, which is right off the globe and
 * wrong once you have landed: sliding to the next state from street level is
 * millions of pixels of ground in two seconds, and no landmark on it holds
 * still long enough to read.
 *
 * Never higher than the camera already is: going next door should not launch
 * it, and arriving from the globe should stay one descent.
 */
function travelZoom(map, center) {
  const here = map.getCenter();
  const span = boundsOf([[here.lng, here.lat], center], maplibregl.LngLatBounds);
  const fitted = map.cameraForBounds(span, { padding: TRAVEL_MARGIN });

  return fitted ? Math.min(map.getZoom(), fitted.zoom) : map.getZoom();
}
/**
 * Back to the resting pose, all four of its numbers at once.
 *
 * @returns {Promise<void>} resolves when the camera has settled, so the
 * caller can hand it back to the orbit.
 */
export function returnToOverview(map, view, { duration }) {
  ++flightId;
  if (prefersReducedMotion()) {
    map.jumpTo(view);
    return Promise.resolve();
  }

  return move(map, { ...view, duration, easing: easeInOutCubic });
}
function move(map, options) {
  return new Promise(resolve => {
    let done = false;
    const finish = () => {
      if (done) return;
      done = true;
      clearTimeout(timer);
      map.off('moveend', finish);
      resolve();
    };
    const timer = setTimeout(finish, options.duration + 600);
    map.on('moveend', finish);
    map.easeTo({ ...options, essential: true });
  });
}
function whenTilesReady(map, timeout) {
  if (map.areTilesLoaded()) return Promise.resolve();

  return new Promise(resolve => {
    const finish = () => {
      clearTimeout(timer);
      map.off('idle', finish);
      resolve();
    };
    const timer = setTimeout(finish, timeout);
    map.on('idle', finish);
  });
}
