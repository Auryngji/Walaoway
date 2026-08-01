/**
 * The bus panel: a number to type, a list of routes, and — once one is open —
 * the stops a bus is coming to, with the way it is pointing.
 *
 * Two states, one panel. Closed, the console lists routes and the search bar
 * filters them. Open, the list gives way to the route's own panel: the next
 * stops with an estimated wait each, a See-all view interleaving every stop
 * with the buses between them, and a pill naming both ends of the trip that
 * turns the route around. The search bar shows the open route's code, and
 * clearing it is one way of closing the route.
 *
 * A list that reorders itself every twenty seconds is a list nobody can tap,
 * so the order is settled by the poll that fills the panel and later ones only
 * change the numbers inside the rows they already made.
 *
 * Rows are built as nodes, never markup: every name here came off a public
 * API, and a route called `<img onerror=…>` should be a silly name, not an
 * afternoon.
 *
 * Displays only — no map, no fetch. js/transit.js holds both ends.
 */

import { busesGoing, stopsWithBuses, wait, wayEnds } from '../lib/live.js';
import { resettle, reveal, standAside } from './sheet.js';
import { el, svgIcon } from './dom.js';

const root = document.getElementById('console');
const place = document.getElementById('bus-place');
const change = document.getElementById('bus-change');
const list = document.getElementById('bus-list');
const filter = document.getElementById('q-bus');
const wipe = filter?.closest('form')?.querySelector('.clear');
const note = document.getElementById('bus-note');
const panel = document.getElementById('route-panel');
const panelStops = document.getElementById('panel-stops');
const wayPill = document.getElementById('way-pill');
const wayFrom = document.getElementById('way-from');
const wayTo = document.getElementById('way-to');
const panelNote = document.getElementById('panel-note');
const staleNote = document.getElementById('bus-stale');
const creditLine = document.getElementById('bus-credit-text');

let out = {};
let regions = [];
let shown = [];
let rows = new Map();
let selected = null;
let way = 0;
let query = '';

/**
 * Which stop the reader picked off the map, as a position in the open way's
 * list. Held here rather than on a row, because a poll rebuilds every row.
 */
let markedStop = null;

/**
 * Which route-and-way the list last scrolled itself for. The list jumps to
 * the first approaching stop exactly once per opening or flip; every later
 * redraw restores wherever the reader had scrolled to, because a poll landing
 * mid-read must not move the page under them.
 */
let scrolledFor = '';

/**
 * A chevron: "this takes you somewhere". Not a character — a glyph typed as
 * text is drawn by whichever font claims the codepoint, which is a different
 * face on every platform and sometimes a different one from the label beside
 * it.
 */
function goGlyph() {
  return svgIcon(['M3.75 2.5L7.25 7 3.75 11.5'], { viewBox: '0 0 11 14', width: '1.75' });
}

const matches = (route, wanted) =>
  !wanted ||
  route.code.toLowerCase().includes(wanted) ||
  route.name.toLowerCase().includes(wanted);

const held = () => shown.find(route => route.id === selected) ?? null;

/**
 * Every stop this direction calls at, in one scrollable list: each stop with
 * the soonest wait a bus will make it there, and the buses themselves slotted
 * between the stop they have passed and the next.
 *
 * One list rather than a short view and a See-all behind a button: the sheet
 * already scrolls, and a rider looking for their stop should scroll to it,
 * not first find the control that permits scrolling to it.
 */
function stopList(route) {
  const current = route.ways[way] ?? route.ways[0];
  const stops = current?.stops ?? [];
  const going = busesGoing(route, way);

  if (!stops.length && !going.length) {
    return el('p', 'fleet empty', route.live?.length
      ? 'None reporting this way right now.'
      : 'No buses reporting on this route.');
  }

  // The server's answer for each stop: a live bus, the timetable standing in
  // for one, or nothing.
  const waits = stops.map(wait);
  const next = waits.findIndex(item => Number.isFinite(item.minutes));

  // No sentence for a direction with nothing running: every stop already
  // says so with a dash where its wait would be.
  const box = el('div', 'fleet next-stops');

  for (const item of stopsWithBuses(current, going)) {
    if (item.kind === 'stop') {
      const due = waits[item.index];
      const leading = item.index === next;

      // A button because it does something — and brings a keyboard and a
      // screen reader with it, which a div would not.
      const row = el('button',
        'stop' + (leading ? ' next' : '') + (item.index === markedStop ? ' on' : ''));
      row.type = 'button';
      row.dataset.stop = String(item.index);
      row.setAttribute('aria-label', `Show ${item.stop.name} on the map`);
      row.append(el('i', 'pip'));
      row.append(el('span', 'stop-name', item.stop.name));
      // A timetable time is dressed differently from a bus on the road, and
      // says so to a screen reader: the two are not the same promise.
      const eta = el('span',
        'eta' + (leading ? ' soon' : '') + (due.kind === 'scheduled' ? ' scheduled' : ''), due.text);
      if (due.kind === 'scheduled') eta.title = 'From the timetable, not a live bus';
      row.append(eta);
      box.append(row);
      continue;
    }

    const bus = item.bus;
    const row = el('div', 'bus');
    row.append(el('i', 'here'));

    const named = el('span', 'bus-named');
    named.append(el('span', 'plate', bus.plate || 'Bus'));

    // Its speed along the line, measured by the server between reports —
    // omitted rather than zeroed when there is nothing to measure yet.
    if (Number.isFinite(bus.speed)) {
      named.append(el('span', 'speed', `${Math.round(bus.speed)} km/h`));
    }
    row.append(named);

    // Filled by tick(), which is where the clock lives. Blank, not guessed.
    row.append(el('span', 'seen'));
    box.append(row);
  }

  return box;
}

/**
 * The open route's panel, drawn whole.
 *
 * The direction pill names both ends, and the names never trade places: each
 * terminus keeps its side of the pill, and flipping the route only moves the
 * colour to the end this way is now heading for. Swapping the words was the
 * old app's confusion — the reader loses which name is which mid-swap.
 */
function renderPanel() {
  const route = held();
  if (!route) return;

  const kept = panelStops.scrollTop;
  panelStops.replaceChildren(stopList(route));

  // Said once above the list as well as on each row: with no bus on the road,
  // every figure below is the timetable's.
  if (panelNote) {
    const stops = (route.ways[way] ?? route.ways[0])?.stops ?? [];
    const timetable = stops.some(stop => wait(stop).kind === 'scheduled');
    panelNote.textContent = timetable ? 'Timetable times: no live bus on this direction right now.' : '';
    panelNote.hidden = !timetable;
  }

  // Jump to the first approaching stop once per opening or flip — and only
  // once a render actually has one, because the first draw can land before
  // the timetable and a jump consumed on an empty list is a jump lost. Every
  // other redraw puts the reader back exactly where they were: a poll landing
  // mid-read must not move the page under them.
  const key = `${route.id}:${way}`;
  const target = key !== scrolledFor ? panelStops.querySelector('.stop.next') : null;
  if (target) {
    scrolledFor = key;
    panelStops.scrollTop = Math.max(0, target.getBoundingClientRect().top
                                       - panelStops.getBoundingClientRect().top - 6);
  } else {
    panelStops.scrollTop = kept;
  }

  // Anchored to the first way's reading of the route, whatever way is drawn.
  const ends = route.ways.length > 1 ? wayEnds(route, 0) : { from: '', to: '' };
  if (ends.from && ends.to) {
    const heading = wayEnds(route, way).to;
    const forward = heading ? heading === ends.to : way === 0;

    wayFrom.textContent = ends.from;
    wayTo.textContent = ends.to;
    wayFrom.classList.toggle('on', !forward);
    wayTo.classList.toggle('on', forward);
    wayPill.hidden = false;
  } else {
    wayPill.hidden = true;
  }

  resettle();
}

function row(route) {
  const wrap = el('div', 'bus-route');

  const head = el('button', 'bus-row');
  head.type = 'button';
  head.dataset.route = route.id;

  head.append(el('span', 'code', route.code));

  const named = el('span', 'named');
  named.append(el('span', 'name',
    route.name || (route.unlisted ? 'Not in the timetable' : '')));
  head.append(named);

  const live = el('span', route.count ? 'live' : 'live none');
  if (route.count) live.append(el('i', 'pulse'));
  live.append(el('span', 'count', route.count ? String(route.count) : '—'));
  head.append(live);

  wrap.append(head);
  return wrap;
}

function draw() {
  root.classList.toggle('route-open', selected !== null);
  panel.hidden = selected === null;

  // While a search is being answered the sheet holds its size — see
  // #console.searching in css/console.css. Results thinning from twelve rows
  // to one must not pull the panel down under the reader's thumb.
  root.classList.toggle('searching', selected === null && !!query.trim());

  const wanted = query.trim().toLowerCase();
  const visible = shown.filter(route => matches(route, wanted));

  list.replaceChildren();
  rows = new Map();

  if (!visible.length) {
    list.append(el('p', 'bus-empty', shown.length
      ? 'No route matches that.'
      : 'No routes yet.'));
  } else {
    for (const route of visible) {
      const node = row(route);
      list.append(node);
      rows.set(route.id, node);
    }
  }

  if (selected !== null) renderPanel();

  // Opening a route swaps a dozen rows for a stop list, which is a big enough
  // swing to leave the sheet measured against the wrong height.
  resettle();
}

/**
 * A poll landed. Patch what changed and leave the rest of the list where it
 * is — a rebuild only when the rows themselves would differ, which is what
 * keeps the scroll position through a poll that lands while somebody reads.
 */
export function updateRoutes(next, { reorder = false } = {}) {
  const arriving = new Map(next.map(route => [route.id, route]));

  // The same routes, not the same order: routeList() sorts buses to the top,
  // so a route losing its last one would reshuffle the list under a thumb.
  // `reorder` is for the first counts of a region: the list was drawn from
  // the timetable alone a moment before, and this is the one time the running
  // routes are allowed to move to the top.
  const same = !reorder && next.length === shown.length &&
    shown.every(route => arriving.has(route.id));

  shown = same ? shown.map(route => arriving.get(route.id)) : next;

  if (!same) return draw();

  for (const route of shown) {
    const node = rows.get(route.id);
    if (!node) continue;

    const live = node.querySelector('.live');
    const count = node.querySelector('.count');
    if (!live || !count) continue;

    count.textContent = route.count ? String(route.count) : '—';
    live.classList.toggle('none', !route.count);

    // The pulse is a child of the same element and only belongs there while
    // something is actually reporting.
    const pulse = live.querySelector('.pulse');
    if (route.count && !pulse) live.prepend(el('i', 'pulse'));
    if (!route.count && pulse) pulse.remove();
  }

  // The waits and the buses between stops move with every poll.
  if (selected !== null) renderPanel();
}

/**
 * Say which place these buses are in, and offer the other one.
 *
 * A statement with a way out rather than a question: the region was worked out
 * from the map, so the common case needs no confirming.
 */
export function showRegion(region) {
  place.textContent = `${region.name} buses`;

  const other = regions.find(item => item.id !== region.id);
  change.hidden = !other;
  if (!other) return;

  // Rebuilt, not assigned: textContent would throw the glyph child away. The
  // chevron trails the label, at the edge you are being sent towards.
  change.replaceChildren(el('span', 'where-to', other.name), goGlyph());
  change.dataset.region = other.id;

  // The name alone is not what the button does. A reader hearing "Penang" has
  // been told a place, not offered one.
  change.setAttribute('aria-label', `Show ${other.name} buses`);
}

/** The places there are buses in, once the server has said. */
export function setRegions(list) {
  regions = list ?? [];
}

/** A line under the list — which network's live data is missing, if any. */
export function busNote(text) {
  note.textContent = text ?? '';
  note.hidden = !text;
}

/** How old the picture is, when it is old enough to be worth saying. */
export function stale(text) {
  if (!staleNote) return;
  if (staleNote.textContent !== (text ?? '')) staleNote.textContent = text ?? '';
  staleNote.hidden = !text;
}

/** The credit the data's licence asks for, as the server words it. */
export function credit(text) {
  if (creditLine && text) creditLine.textContent = text;
}

/** Open a route, or close it: tapping the row of the open one shuts it. */
export function selectRoute(id) {
  // A different route starts on its own first direction, or the line drawn
  // would depend on what was open a moment ago.
  if (selected !== id) way = 0;

  // Position 12 of another route is a different corner of the city.
  markedStop = null;
  scrolledFor = '';

  selected = selected === id ? null : id;

  // The search bar carries the open route's code, so what the bar says and
  // what the map shows cannot disagree — and clearing it is closing it.
  const route = held();
  query = route ? route.code : '';
  if (filter) filter.value = query;
  wipe?.classList.toggle('off', !query);

  draw();
  return selected;
}

export const openRoute = () => selected;

/** Which direction of the open route is drawn. */
export const openWay = () => way;

/**
 * Answer a tap on the map by picking that stop out of the panel — scrolled to
 * as well as marked, since every stop is in the one list now.
 *
 * `scroll` is off when the pick came from this list, where the row is already
 * under the reader's finger.
 */
export function markStop(index, { scroll = true } = {}) {
  markedStop = Number.isInteger(index) ? index : null;

  renderPanel();

  if (markedStop === null || !scroll) return;

  const row = panelStops.querySelector('.stop.on');
  if (row) centreIn(panelStops, row);
}

/**
 * Scroll one list, and nothing else.
 *
 * Not scrollIntoView: it scrolls every scrollport between the row and the
 * document, and `overflow: hidden` does not opt an element out of being one.
 * Writing scrollTop names the one thing allowed to move.
 *
 * Centred rather than merely brought inside the edge, because a stop means
 * something by what surrounds it. The visible strip is measured against the
 * window: a sheet shows a strip off the top of a panel taller than the
 * screen, and the middle of the list's own box can be a point nobody can see.
 */
function centreIn(port, row) {
  const box = row.getBoundingClientRect();
  const frame = port.getBoundingClientRect();

  const top = Math.max(frame.top, 0);
  const seen = Math.min(frame.bottom, window.innerHeight || frame.bottom) - top;

  const enough = seen > box.height;
  const middle = (enough ? top : frame.top) + ((enough ? seen : frame.height) - box.height) / 2;

  const to = port.scrollTop + (box.top - middle);
  if (Number.isFinite(to)) port.scrollTop = Math.max(0, to);
}

/**
 * Advance the counters, once a second.
 *
 * Written straight onto the existing spans rather than by rebuilding the
 * rows, because the only thing changing is one number per bus.
 *
 * @param {Map<string, number>} ages seconds per vehicle, from map/buses.js
 */
export function tick(ages) {
  for (const row of panelStops.querySelectorAll('.fleet .bus')) {
    const seen = row.querySelector('.seen');
    const age = ages.get(row.querySelector('.plate')?.textContent);
    if (seen) seen.textContent = Number.isFinite(age) ? `${age}s` : '';
  }
}

/** Start again on a network change: no selection, no filter, an empty list. */
export function resetRoutes() {
  selected = null;
  way = 0;
  scrolledFor = '';
  markedStop = null;
  shown = [];
  rows = new Map();
  query = '';
  if (filter) filter.value = '';
  wipe?.classList.add('off');
  list.replaceChildren();
  root.classList.remove('route-open');
  root.classList.remove('searching');
  panel.hidden = true;
}

export function bindTransit(handlers) {
  out = handlers;

  change.addEventListener('click', () => {
    if (change.dataset.region) out.onRegion(change.dataset.region);
  });

  list.addEventListener('click', event => {
    const head = event.target.closest?.('.bus-row');
    if (!head) return;

    const route = shown.find(item => item.id === head.dataset.route);
    if (!route) return;

    out.onRoute(route, selectRoute(route.id) !== null);

    // The answer lands on the map, and a sheet left at full — where a search
    // put it — would be standing in front of it.
    standAside();
  });

  wayPill.addEventListener('click', () => {
    const route = held();
    if (!route || route.ways.length < 2) return;

    way = (way + 1) % route.ways.length;
    markedStop = null;
    renderPanel();
    out.onFlip(route);
  });

  // Not covered by the test suite.
  panelStops.addEventListener('click', event => {
    const stop = event.target.closest?.('.stop');
    if (stop) out.onStop?.(Number(stop.dataset.stop));
  });

  filter?.addEventListener('input', () => {
    // Typing over the open route's code is asking a new question, and the
    // panel it closes belongs to the old one.
    const route = held();
    if (route && filter.value.trim().toLowerCase() !== route.code.toLowerCase()) {
      selected = null;
      scrolledFor = '';
      markedStop = null;
      out.onRoute(route, false);
    }
    query = filter.value;
    wipe?.classList.toggle('off', !filter.value);
    draw();

    // Typing with the sheet resting at peek is asking a question whose
    // answer lands below the fold.
    if (filter.value.trim()) reveal();
  });

  filter?.closest('form')?.addEventListener('submit', event => event.preventDefault());

  wipe?.addEventListener('click', () => {
    const route = held();
    if (route) {
      selected = null;
      scrolledFor = '';
      markedStop = null;
      out.onRoute(route, false);
    }
    filter.value = '';
    query = '';
    wipe.classList.add('off');
    draw();
    standAside();
    filter.focus();
  });
}
