import { ORBIT } from '../config.js';
import { prefersReducedMotion } from '../motion.js';

/**
 * The resting camera's slow turn around whatever it is centred on.
 *
 * Runs only while nothing else wants the camera, and hands it over the
 * moment anybody reaches for it: the first touch of the canvas stops the
 * orbit outright — before the drag has travelled far enough to register as
 * a camera move, so the world is already still under the finger that
 * grabbed it. Programmatic flights are caught by movestart, whose events
 * from the orbit's own per-frame writes are flagged and ignored, or the
 * first frame would cancel the second.
 *
 * Time-based rather than per-frame, so the pace is the config's own on any
 * refresh rate.
 */

let frame = null;
let writing = false;
let watched = null;

export function startOrbit(map) {
  if (frame !== null || prefersReducedMotion()) return;

  if (watched !== map) {
    watched = map;
    map.on('movestart', () => { if (!writing) stopOrbit(); });

    const canvas = map.getCanvas();
    for (const reach of ['pointerdown', 'touchstart', 'wheel']) {
      canvas.addEventListener(reach, () => stopOrbit(), { passive: true });
    }
  }

  let last = performance.now();
  const step = now => {
    const turned = ORBIT.degreesPerSecond * (now - last) / 1000;
    last = now;

    writing = true;
    map.jumpTo({ bearing: map.getBearing() + turned });
    writing = false;

    frame = requestAnimationFrame(step);
  };
  frame = requestAnimationFrame(step);
}

export function stopOrbit() {
  if (frame !== null) cancelAnimationFrame(frame);
  frame = null;
}
