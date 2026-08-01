const panel = document.getElementById('console');
const hud = document.getElementById('hud');

const EDGE = 40;
const HUD_GAP = 16;
const MIN_CANVAS = 60;
const rootPx = name =>
  parseFloat(getComputedStyle(document.documentElement).getPropertyValue(name));
export function routePadding() {
  const sheet = rootPx('--sheet-visible');

  const padding = Number.isFinite(sheet)
    ? { top: EDGE, bottom: floor(sheet), left: EDGE, right: EDGE }
    : { top: EDGE, bottom: floor(null), left: panel.getBoundingClientRect().width + EDGE, right: EDGE };

  return fitInside(padding, window.innerWidth, window.innerHeight);
}
/**
 * Where to aim so the console does not stand on top of what you asked to see.
 * The map fills the window but is never all in view — a panel down one side on
 * wide screens, a sheet across the bottom on narrow ones. Centring a point in
 * the container centres it behind that; this shifts it to the middle of the
 * strip actually showing. Reads as easeTo does: pixels from the container
 * centre, y downward.
 */
export function cameraOffset() {
  const sheet = rootPx('--sheet-visible');

  return Number.isFinite(sheet)
    ? [0, -sheet / 2]
    : [panel.getBoundingClientRect().width / 2, 0];
}
function floor(sheet) {
  if (sheet === null) return window.innerHeight - hud.getBoundingClientRect().top + HUD_GAP;

  const cluster = rootPx('--hud-lift') + rootPx('--hud-size') + rootPx('--hud-gap');
  return sheet + cluster + hud.offsetHeight + HUD_GAP;
}
function fitInside(padding, width, height) {
  const horizontal = padding.left + padding.right;
  const vertical = padding.top + padding.bottom;

  if (horizontal > width - MIN_CANVAS) {
    const scale = Math.max(0, (width - MIN_CANVAS) / horizontal);
    padding.left *= scale;
    padding.right *= scale;
  }
  if (vertical > height - MIN_CANVAS) {
    const scale = Math.max(0, (height - MIN_CANVAS) / vertical);
    padding.top *= scale;
    padding.bottom *= scale;
  }
  return padding;
}
