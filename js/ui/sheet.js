const panel = document.getElementById('console');
const grip = document.getElementById('grip');
const busHead = document.getElementById('bus-head');
const panelHead = document.getElementById('panel-head');
const status = document.getElementById('status');
const hud = document.getElementById('hud');

const NARROW = window.matchMedia('(max-width: 700px)');

const FLICK = 0.45;

const SLOP = 4;

const ORDER = ['peek', 'mid', 'full'];

/**
 * How much of the screen the middle detent gives the console.
 *
 * The map is the subject and the console is what you ask it with, so the
 * split favours the map: two fifths here leaves three fifths of the screen
 * showing the thing being talked about. It was a half, which read as an even
 * argument between the two and left a phone-sized map with barely a route on
 * it — and the console has never needed the room, since the list inside it
 * scrolls and the sheet drags to full for anyone who wants more.
 *
 * Named `mid` and not `half` now that it is not one. The detent it describes
 * is the one between closed and open, whatever fraction that turns out to be.
 */
const MID = 0.4;

/**
 * Where the sheet starts. Mid, not peek: the route list is the app, and at
 * peek a first-time visitor sees a search field and a status line with no
 * hint that a list sits under them. Mid shows the list and still leaves most
 * of the map; the grip and a drag put it anywhere else.
 */
let detent = 'mid';
let drag = null;
let dragged = false;
/**
 * Peek has to reach past everything that is worth reading without opening the
 * sheet: in list mode the region line and the status line, in route mode the
 * panel's own head — whichever of them is up.
 *
 * Anything outside the panel must stay off this list: peek is a height of the
 * panel's own box, and a bottom edge measured elsewhere is not one.
 *
 * Taking the lowest of them rather than the first means none is cut off,
 * and it does not care what order they come in. The narrow layout orders the
 * status line directly beneath the head so that "lowest" stays a few pixels
 * and not the whole panel; the two belong together, and console.css says so
 * on its side.
 *
 * Measuring something that can be display: none gives a zero box, a negative
 * peek, and a sheet parked off the bottom of the screen with nothing but the
 * map showing — so a box with no height is not a candidate at all.
 */
const peekBottom = () => {
  const bottoms = [busHead, panelHead, status]
    .map(node => node.getBoundingClientRect())
    .filter(box => box.height > 0)
    .map(box => box.bottom);

  return bottoms.length ? Math.max(...bottoms) : null;
};

function heights() {
  const box = panel.getBoundingClientRect();
  const full = box.height;
  const bottom = peekBottom();
  const peek = bottom === null
    ? full
    : Math.max(0, Math.min(bottom - box.top, full));
  const mid = Math.min(Math.max(window.innerHeight * MID, peek), full);
  return { peek, mid, full };
}
function show(visible, full) {
  // Publish the height we are moving to, derived from the same freshly measured
  // box the transform is. Reading the panel back after setting the transform
  // looks more honest but is not: on narrow screens the panel transitions its
  // transform, and a box read inside that transition still reports where the
  // sheet is leaving from, not where it lands. The HUD and the map credit both
  // position off this number, so one step of lag parks them under the sheet.
  const onScreen = Math.max(0, Math.min(visible, full));

  panel.style.transform = `translateY(${full - onScreen}px)`;
  document.documentElement.style.setProperty('--sheet-visible', `${onScreen.toFixed(2)}px`);
}
function snap(name) {
  const h = heights();
  detent = name;
  show(h[name], h.full);

  grip.setAttribute('aria-expanded', String(name !== 'peek'));
  grip.setAttribute('aria-label',
    name === 'full' ? 'Collapse the bus panel' : 'Expand the bus panel');
  hud.classList.toggle('tucked', name === 'full');
}

const clamp = (n, lo, hi) => Math.min(hi, Math.max(lo, n));
const shift = dir => ORDER[clamp(ORDER.indexOf(detent) + dir, 0, ORDER.length - 1)];
const cycle = () => (detent === 'full' ? 'peek' : shift(1));

const nearest = (visible, h) => ORDER.reduce((best, name) =>
  Math.abs(h[name] - visible) < Math.abs(h[best] - visible) ? name : best);

/**
 * Whether the gesture starting here belongs to a list rather than to the sheet.
 *
 * A region that scrolls owns what starts inside it: console.css marks those
 * .scroller and gives them touch-action: pan-y, and the two files have to agree
 * or a flick through the recents drags the whole sheet while the browser also
 * pans it, which is what it did.
 *
 * Asking whether the region has anything to scroll, rather than only where the
 * finger landed, is what keeps the sheet reachable. Two recents and an empty
 * card do not scroll, and on a full-height sheet the list is most of what there
 * is to put a thumb on — refusing to move then would leave the reader poking at
 * a strip of grip.
 */
const scrolls = node => {
  const region = node.closest('.scroller');
  return !!region && region.scrollHeight > region.clientHeight;
};

function onDown(e) {
  // Cleared before the guard, not after it: a press that starts no drag is
  // still a press, and leaving the flag standing from the previous gesture
  // would eat the tap that follows it — the drag that opens the sheet is
  // exactly what makes the list long enough to be exempt on the way back.
  dragged = false;

  if (!NARROW.matches || scrolls(e.target)) return;

  const h = heights();
  drag = {
    id: e.pointerId,
    onGrip: !!e.target.closest('#grip'),
    held: false,
    h,
    fromY: e.clientY,
    fromV: h[detent],
    lastY: e.clientY,
    lastAt: e.timeStamp,
    speed: 0
  };

  document.documentElement.classList.add('sheet-placing');
}

function onMove(e) {
  if (!drag || e.pointerId !== drag.id) return;

  /**
   * Capture the pointer only once the gesture has become a drag.
   *
   * Taken on pointerdown, as it was, capture sends the click that follows to
   * the panel rather than to whatever was pressed — so every control inside a
   * region with nothing to scroll was dead to a mouse. `scrolls` is what
   * decides whether the sheet claims the gesture at all, and it asks whether
   * the region has anything to scroll rather than what was pressed; a place
   * card that happens to fit therefore hands the whole card to the sheet,
   * buttons and all. That is not hypothetical: the card was trimmed to a name,
   * an address and three actions, which fits without scrolling on a tall
   * window at phone width, and Directions stopped responding there while it
   * kept working on a phone — where the viewport is shorter, the same card
   * overflows, and `scrolls` says yes.
   *
   * Past the slop there is no click worth protecting: swallowTap eats it
   * anyway, because a drag ends on whatever it began on.
   */
  if (!drag.held && Math.abs(e.clientY - drag.fromY) >= SLOP) {
    panel.setPointerCapture(drag.id);
    drag.held = true;
  }

  const dt = e.timeStamp - drag.lastAt;
  if (dt > 0) drag.speed = (e.clientY - drag.lastY) / dt;
drag.lastY = e.clientY;
  drag.lastAt = e.timeStamp;

  const want = drag.fromV - (e.clientY - drag.fromY);
  show(clamp(want, drag.h.peek, drag.h.full), drag.h.full);
}

function onUp(e) {
  if (!drag || e.pointerId !== drag.id) return;

  const { onGrip, speed, h, fromV, fromY, lastY } = drag;
  drag = null;
  document.documentElement.classList.remove('sheet-placing');

  const moved = lastY - fromY;
  dragged = Math.abs(moved) >= SLOP;

  if (!dragged) return snap(onGrip ? cycle() : detent);

  if (Math.abs(speed) > FLICK) return snap(shift(speed > 0 ? -1 : 1));

  snap(nearest(clamp(fromV - moved, h.peek, h.full), h));
}

function onClick(e) {
  if (NARROW.matches && e.detail === 0) snap(cycle());
}

/**
 * The tap that a drag leaves behind.
 *
 * The panel and everything in it travel with the finger, so a drag that began
 * on a recent row ends on that same row: pointerdown and pointerup share a
 * target and the browser calls the pair a click. Placing the sheet by whatever
 * was under the thumb was then also opening a place, switching a tab, or
 * dialling a number off the card. Capture phase, so it never reaches them.
 */
function swallowTap(e) {
  if (!dragged) return;
  dragged = false;
  e.stopPropagation();
  e.preventDefault();
}

function onKey(e) {
  if (!NARROW.matches) return;
  const dir = e.key === 'ArrowUp' ? 1 : e.key === 'ArrowDown' ? -1 : 0;
  if (!dir) return;
  e.preventDefault();
  snap(shift(dir));
}
function relayout() {
  if (NARROW.matches) return snap(detent);

  panel.style.transform = '';
  document.documentElement.style.removeProperty('--sheet-visible');
  hud.classList.remove('tucked');
}
function place() {
  const root = document.documentElement;
  root.classList.add('sheet-placing');
  relayout();
  void panel.offsetHeight;
  root.classList.remove('sheet-placing');
}

/**
 * Re-settle at the current detent without the glide.
 *
 * The glide belongs to hands: a grip tap or a drag reads as travel. Content
 * does not get one — the route list landing two seconds after load grew the
 * panel and sent the sheet visibly sliding up the screen, a burst of motion
 * nobody asked for. The wrapper suppresses the transition on everything
 * that follows --sheet-visible too, or the HUD would glide alone.
 */
function resettleQuietly() {
  const root = document.documentElement;
  root.classList.add('sheet-placing');
  snap(detent);
  void panel.offsetHeight;
  root.classList.remove('sheet-placing');
}
export function bindSheet() {
  panel.addEventListener('pointerdown', onDown);
  panel.addEventListener('pointermove', onMove);
  panel.addEventListener('pointerup', onUp);
  panel.addEventListener('pointercancel', onUp);
  panel.addEventListener('click', swallowTap, true);

  grip.addEventListener('click', onClick);
  grip.addEventListener('keydown', onKey);

  NARROW.addEventListener('change', place);
  window.addEventListener('resize', place);

  // The console changes height on its own — the list renders, a route opens.
  // Publishing once at startup leaves everything that dodges the sheet reading
  // a number from before any of that happened. Transform does not affect
  // border-box size, so re-snapping cannot loop.
  const resize = new ResizeObserver(() => { if (NARROW.matches) resettleQuietly(); });
  resize.observe(panel);

  place();
}

/**
 * Come down to mid if the sheet is covering the whole screen, for an action in
 * the console whose answer lands on the map.
 *
 * Only downwards, and only from full: a sheet the reader has already put down
 * stays down. Mid rather than peek so the list stays readable above the map.
 */
export function standAside() {
  if (NARROW.matches && detent === 'full') snap('mid');
}

/**
 * Take the sheet to full, for a question being typed: on a phone the
 * keyboard covers the bottom half of the screen — precisely where a resting
 * sheet lives — so the answers must move to the strip above it, which is
 * the top of a full sheet docked under the header. css/console.css moves
 * the searching sheet's top edge for the same moment.
 */
export function reveal() {
  if (NARROW.matches && detent !== 'full') snap('full');
}

/**
 * Re-settle at whatever detent is current, after the content changed size.
 *
 * The ResizeObserver in bindSheet catches most of this, but it watches the
 * panel's border box and the panel is capped at the screen height — so once
 * the content is past that cap the box stops changing and the observer stops
 * firing. A list that grows from six rows to eighty crosses the cap on the way
 * up, and the last thing the observer saw was a height the panel no longer has.
 *
 * The visible symptom is `--sheet-visible` disagreeing with where the sheet
 * actually is, which puts the HUD behind the sheet and the map credit below
 * the fold — both of which position off that one number.
 */
export function resettle() {
  if (NARROW.matches) resettleQuietly();
}
