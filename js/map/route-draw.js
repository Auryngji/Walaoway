import { ROUTE_DRAW, ROUTE_SHINE } from '../config.js';
import { measureLine, pointAt } from '../lib/geo.js';
import { prefersReducedMotion } from '../motion.js';
import { BUS, setLineGeometry, setShineGeometry } from './create.js';
import { easeInOutCubic } from './animate.js';

/**
 * Tracing a line onto the map, head first.
 *
 * Works on whichever named line it is pointed at, with the same easing over
 * the same duration, because it is the same gesture.
 *
 * The distance maths is lib/geo.js's, which is the copy with tests.
 */

const lerp = (a, b, t) => [a[0] + (b[0] - a[0]) * t, a[1] + (b[1] - a[1]) * t];

/**
 * Animation handles, per line.
 *
 * Per line rather than three module variables: with one set, cancelling a bus
 * route's draw would stop the journey's shine dead.
 */
const running = new Map();

const handleFor = name => {
  let held = running.get(name);
  if (!held) { held = { frame: null, shineFrame: null, shineTimer: null }; running.set(name, held); }
  return held;
};

export function cancelRouteDraw(name = BUS) {
  const held = handleFor(name);
  if (held.frame !== null) cancelAnimationFrame(held.frame);
  if (held.shineFrame !== null) cancelAnimationFrame(held.shineFrame);
  if (held.shineTimer !== null) clearInterval(held.shineTimer);
  held.frame = null;
  held.shineFrame = null;
  held.shineTimer = null;
}

function shineSegment(coords, distances, from, to) {
  const points = [pointAt(coords, distances, from)];
  for (let i = 1; i < distances.length - 1; i++) {
    if (distances[i] > from && distances[i] < to) points.push(coords[i]);
  }
  points.push(pointAt(coords, distances, to));
  return { type: 'LineString', coordinates: points };
}

/**
 * Send a light along the line, over and over, to say which way it runs.
 *
 * The comet grows out of the start and is swallowed by the end rather than
 * appearing and vanishing whole: its head travels one comet-length past the
 * route's end and both ends are clamped to the road. So nothing pops into being
 * mid-map, and the arrival lands on the destination rather than a frame short
 * of it — which is the frame that says where the route was going.
 *
 * Constant speed, deliberately: easing would take the middle of the line at
 * nearly twice the average, and a direction is read by following something.
 */
export function startRouteShine(map, geometry, { into = BUS } = {}) {
  if (prefersReducedMotion() || geometry.coordinates.length < 2) return;

  const coords = geometry.coordinates;
  const distances = measureLine(coords);
  const total = distances[distances.length - 1];
  if (!total) return;

  const held = handleFor(into);

  const span = total * ROUTE_SHINE.length;
  const reach = total + span;

  const play = () => {
    const started = performance.now();
    const step = now => {
      const progress = Math.min((now - started) / ROUTE_SHINE.duration, 1);

      const head = reach * progress;
      const tip = Math.min(head, total);
      const tail = Math.max(0, head - span);

      // Nothing to draw on the first frame and the last, where the comet has
      // no length yet or no length left.
      setShineGeometry(map, into, tip > tail
        ? shineSegment(coords, distances, tail, tip)
        : null);

      if (progress < 1) held.shineFrame = requestAnimationFrame(step);
      else {
        held.shineFrame = null;
        setShineGeometry(map, into, null);
      }
    };
    held.shineFrame = requestAnimationFrame(step);
  };

  play();
  held.shineTimer = window.setInterval(play, ROUTE_SHINE.interval);
}

/**
 * Draw a line geometry, animating the head from start to finish.
 *
 * `onHead` is told how far along the line the head has got, for anything that
 * has to arrive with the line rather than beside it — the buses and stops are
 * placed along this same line, so the head is all they need.
 *
 * Called once at zero before the first frame, and once with the whole length
 * when there is no animation to have: a follower told nothing in that case
 * would be masked by a sweep that never runs.
 *
 * @param {object} map
 * @param {{type: 'LineString', coordinates: Array<[number, number]>}} geometry
 * @param {{duration?: number, into?: string, onHead?: (head: number, total: number) => void}} [options]
 * @returns {Promise<void>} resolves when the full line is on screen
 */
export function drawRoute(
  map, geometry, { duration = ROUTE_DRAW.duration, into = BUS, onHead } = {}
) {
  cancelRouteDraw(into);

  const coords = geometry.coordinates;
  const distances = measureLine(coords);
  const total = distances[distances.length - 1];

  if (coords.length < 2 || total === 0 || prefersReducedMotion()) {
    setLineGeometry(map, into, geometry);
    onHead?.(total, total);
    return Promise.resolve();
  }

  const held = handleFor(into);

  // Said now rather than from inside the first frame. Whatever is following the
  // head is drawn in the same paint as the line's first pixels, and a frame
  // late is a frame of it standing on road that is not there yet.
  onHead?.(0, total);

  return new Promise(resolve => {
    const start = performance.now();

    let cursor = 1;
    const drawn = [coords[0]];

    const step = now => {
      const progress = Math.min((now - start) / duration, 1);
      const target = total * easeInOutCubic(progress);

      while (cursor < coords.length && distances[cursor] <= target) {
        drawn.push(coords[cursor]);
        cursor++;
      }

      let line = drawn;
      if (cursor < coords.length) {
        const from = distances[cursor - 1];
        const span = distances[cursor] - from;
        const t = span > 0 ? (target - from) / span : 0;
        line = [...drawn, lerp(coords[cursor - 1], coords[cursor], t)];
      }

      setLineGeometry(map, into, { type: 'LineString', coordinates: line });
      onHead?.(target, total);

      if (progress < 1) {
        held.frame = requestAnimationFrame(step);
      } else {
        held.frame = null;
        resolve();
      }
    };

    held.frame = requestAnimationFrame(step);
  });
}
