/** The frame loop three of these layers were each running for themselves. */

/**
 * Slow at both ends. This is the curve the camera moves on, handed to
 * MapLibre's own `easing` option rather than driven frame by frame.
 */
export const easeInOutCubic = t =>
  t < 0.5 ? 4 * t * t * t : 1 - Math.pow(-2 * t + 2, 3) / 2;

/** Fast first, then settling. What a thing arriving looks like. */
const easeOutCubic = t => 1 - Math.pow(1 - t, 3);

/**
 * Run one animation and hand back the way to stop it.
 *
 * `alive` is asked before every frame because a layer can be removed while a
 * flight is still running — a route redrawn, a panel closed — and writing a
 * paint property to a layer that has gone throws. A loop that stops this way
 * deliberately does not call `settle`: there is nothing left to settle onto.
 *
 * @param {{ms: number, alive: () => boolean,
 *           frame: (eased: number) => void, settle?: () => void}} spec
 * @returns {() => void} stops the run; safe to call after it has finished
 */
export function animate({ ms, alive, frame, settle }) {
  let id = null;
  const started = performance.now();

  const step = now => {
    if (!alive()) { id = null; return; }

    const progress = Math.min((now - started) / ms, 1);
    frame(easeOutCubic(progress));

    if (progress < 1) {
      id = requestAnimationFrame(step);
      return;
    }

    id = null;
    settle?.();
  };

  id = requestAnimationFrame(step);

  return () => {
    if (id !== null) cancelAnimationFrame(id);
    id = null;
  };
}
