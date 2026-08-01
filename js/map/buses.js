/**
 * Buses, where the feed last saw them — and how long ago that was.
 *
 * Three decisions here are easy to undo by accident:
 *
 * No dead reckoning. A bus reports about once a minute, by which time it has
 * moved a couple of hundred metres. Carrying the dot forward at its last known
 * pace looked like motion and was invention. The dot stays where the bus said
 * it was and dims with the time since — which is the age of the fix, drawn.
 *
 * The fade does not reach nothing. A vanished bus is indistinguishable from one
 * that stopped running; dropping one is the server's decision, after
 * vehicles.hide_after_s in config/walaoway.json.
 *
 * A new position is jumped to, not slid to. A dot easing two hundred metres
 * reads as a map struggling to keep up.
 */

import { ROUTE_COLOR, ROUTE_CORE_COLOR } from '../config.js';
import { maplibregl } from './create.js';
import { emptyCollection } from '../lib/geo.js';
import { prefersReducedMotion } from '../motion.js';

const SOURCE = 'buses';
const HALO_LAYER = 'bus-halo';
const DOT_LAYER = 'bus-dot';
const BADGE_LAYER = 'bus-badge';
const BADGE_IMAGE = 'bus-badge-glyph';
const CHEV_LAYER = 'bus-chev';
const CHEV_IMAGE = 'bus-chev-glyph';
const HIT_LAYER = 'bus-hit';

/**
 * What a tap on a bus lands on, named for anyone who has to lose to it.
 *
 * Buses and stops both stand on the route line and both take a fingertip-sized
 * target, so on a busy route the two overlap constantly. A tap that hits both
 * belongs to the bus: it is the live thing, and it is the smaller and more
 * deliberate of the two things to aim at. See onStopPick in map/stops.js.
 */
export const BUS_HIT_LAYER = HIT_LAYER;

/**
 * How faint a dot gets between updates, and how quickly it gets there.
 *
 * Halved every ten seconds rather than sliding down a straight line: a line
 * spends its first half looking almost new, which is a dot claiming to be fresh
 * when it is a quarter of a minute stale.
 *
 * The floor is not nothing — see the note at the top of the file.
 */
const FADE_FLOOR = 0.25;
const FADE_HALF_LIFE_MS = 10000;

/**
 * When the decay is close enough to the floor to stop redrawing it.
 *
 * Six half-lives leaves under 2% of the drop, which is less than a screen can
 * show. Past this the picture is still until the next poll.
 */
const FADE_SETTLED_MS = FADE_HALF_LIFE_MS * 6;

/**
 * How often the fade is redrawn.
 *
 * Nothing moves, so this only has to be often enough that a decay measured in
 * seconds has no visible steps.
 */
const PAINT_MS = 250;

/** What the last poll said, keyed the same way. */
let latest = new Map();

/**
 * Per bus: the fix it is showing, and when this browser heard it.
 *
 * Timed off performance.now() and nothing else: the feed's clock and this
 * device's are not the same clock, and the skew would land in the fade.
 */
let fixes = new Map();

let frame = null;

/** The label riding one bus, and which bus that is. */
let label = null;
let labelled = null;

/**
 * How far along the route's line its drawing head has got, in metres — or null
 * when no line is being drawn and every bus is on screen. See revealBuses.
 */
let revealed = null;

/**
 * The bus mark: a badge, drawn once into an ImageData.
 *
 * An orange disc in a white ring with the little dark bus inside — body,
 * one window band, two wheels, nothing else. It never rotates, so it is
 * upright at every bearing; the shine running along the line is what says
 * which way the route flows.
 *
 * A canvas rather than a sprite entry: the sprite belongs to OpenFreeMap,
 * and adding to it would mean owning a copy of it.
 */
function busBadge(scale) {
  const size = 22 * scale;
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;

  const ctx = canvas.getContext('2d');
  if (!ctx || typeof ctx.roundRect !== 'function') return null;

  ctx.scale(scale, scale);

  ctx.beginPath();
  ctx.arc(11, 11, 8, 0, Math.PI * 2);
  ctx.fillStyle = ROUTE_COLOR;
  ctx.fill();
  ctx.lineWidth = 1.8;
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.96)';
  ctx.stroke();

  ctx.fillStyle = 'rgba(10, 11, 13, 0.9)';
  ctx.beginPath();
  ctx.roundRect(7.9, 6.9, 6.2, 6.4, 1.4);
  ctx.fill();
  for (const x of [9.7, 12.3]) {
    ctx.beginPath();
    ctx.arc(x, 13.6, 0.85, 0, Math.PI * 2);
    ctx.fill();
  }

  ctx.beginPath();
  ctx.roundRect(8.9, 8, 4.2, 2.2, 0.7);
  ctx.fillStyle = ROUTE_CORE_COLOR;
  ctx.fill();

  return ctx.getImageData(0, 0, size, size);
}

/**
 * The same badge with a chevron in place of the bus: for a bus whose feed
 * reported a heading, the disc turns to point it. The bus-glyph badge stays
 * for the rest — an arrow that does not know its direction would point
 * north, and that is a confident lie where the bus glyph is an honest one.
 */
function busChevron(scale) {
  const size = 22 * scale;
  const canvas = document.createElement('canvas');
  canvas.width = size;
  canvas.height = size;

  const ctx = canvas.getContext('2d');
  if (!ctx) return null;

  ctx.scale(scale, scale);

  ctx.beginPath();
  ctx.arc(11, 11, 8, 0, Math.PI * 2);
  ctx.fillStyle = ROUTE_COLOR;
  ctx.fill();
  ctx.lineWidth = 1.8;
  ctx.strokeStyle = 'rgba(255, 255, 255, 0.96)';
  ctx.stroke();

  ctx.beginPath();
  ctx.moveTo(11, 6.2);
  ctx.lineTo(15.4, 14.6);
  ctx.lineTo(11, 12.3);
  ctx.lineTo(6.6, 14.6);
  ctx.closePath();
  ctx.fillStyle = 'rgba(10, 11, 13, 0.9)';
  ctx.fill();

  return ctx.getImageData(0, 0, size, size);
}

/**
 * How solid a bus is drawn: its own brightness, scaled to the layer's weight.
 *
 * One number per bus, from paint(), so every layer fades together instead of
 * each having its own opinion of what stale looks like.
 */
const solidity = full => ['*', full, ['get', 'fade']];

export function addBusLayers(map) {
  map.addSource(SOURCE, { type: 'geojson', data: emptyCollection() });

  // Retina or not, ask for the 2x glyph: it is a couple of KB of canvas and
  // the alternative is a soft mark on every phone sold in a decade.
  let badged = false;
  let aimable = false;
  try {
    const badge = busBadge(2);
    if (badge) {
      map.addImage(BADGE_IMAGE, badge, { pixelRatio: 2 });
      badged = true;
    }
    const chev = busChevron(2);
    if (chev) {
      map.addImage(CHEV_IMAGE, chev, { pixelRatio: 2 });
      aimable = true;
    }
  } catch {
    // No canvas, or an addImage that did not take. Every bus falls back to
    // the dot below, which is a worse map but a working one.
    badged = false;
    aimable = false;
  }

  map.addLayer({
    id: HALO_LAYER,
    type: 'circle',
    source: SOURCE,
    paint: {
      'circle-color': ROUTE_COLOR,
      'circle-opacity': solidity(0.16),
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 8, 6, 13, 11, 18, 17],
      'circle-blur': 0.85
    }
  });

  // Every bus, always: from afar it is the whole mark, and up close it is
  // the ground the badge lands on as it fades in.
  map.addLayer({
    id: DOT_LAYER,
    type: 'circle',
    source: SOURCE,
    paint: {
      'circle-color': ROUTE_COLOR,
      'circle-opacity': solidity(1),
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 8, 3.5, 13, 6.5, 18, 9.5],
      'circle-stroke-color': '#0b0c0e',
      'circle-stroke-width': 1.6,
      'circle-stroke-opacity': solidity(0.9)
    }
  });

  hitTarget(map);

  // Both badges fade in on the stop beads' band — inside a ten-pixel mark
  // they are mud, so from afar the dot alone carries the light. The chevron
  // turns with the bus's reported heading; the bus glyph holds for a bus
  // that never reported one.
  // Zoom outermost, the fade inside its outputs: MapLibre only accepts
  // ["zoom"] at the top of a step or interpolate, and a layer whose paint
  // fails validation is dropped whole — which is how these badges spent a
  // day as invisible dots.
  const badgeOpacity = ['interpolate', ['linear'], ['zoom'],
    11.5, 0,
    13, solidity(1)];
  const badgeSize = ['interpolate', ['linear'], ['zoom'], 11.5, 0.9, 13, 1.1, 18, 1.5];

  if (badged) {
    map.addLayer({
      id: BADGE_LAYER,
      type: 'symbol',
      source: SOURCE,
      filter: aimable ? ['!=', ['get', 'aimed'], 1] : ['all'],
      layout: {
        'icon-image': BADGE_IMAGE,
        'icon-size': badgeSize,
        'icon-allow-overlap': true,
        'icon-ignore-placement': true
      },
      paint: { 'icon-opacity': badgeOpacity }
    });
  }

  if (aimable) {
    map.addLayer({
      id: CHEV_LAYER,
      type: 'symbol',
      source: SOURCE,
      filter: ['==', ['get', 'aimed'], 1],
      layout: {
        'icon-image': CHEV_IMAGE,
        'icon-size': badgeSize,
        'icon-rotate': ['get', 'bearing'],
        // Turn with the map, not with the screen: a bearing is a compass
        // direction, so it has to survive the map being rotated.
        'icon-rotation-alignment': 'map',
        'icon-allow-overlap': true,
        'icon-ignore-placement': true
      },
      paint: { 'icon-opacity': badgeOpacity }
    });
  }
}

/**
 * An invisible circle over each bus, which is what a tap actually lands on.
 *
 * Not the visible mark's job twice over: the glyph is a third of a fingertip,
 * and a symbol's queryable area is not its drawn quad — a click at a bus's own
 * projected coordinate returned nothing. Circles query by radius.
 */
function hitTarget(map) {
  map.addLayer({
    id: HIT_LAYER,
    type: 'circle',
    source: SOURCE,
    paint: {
      'circle-color': ROUTE_COLOR,
      'circle-opacity': 0,
      'circle-radius': ['interpolate', ['linear'], ['zoom'], 8, 11, 13, 15, 18, 20]
    }
  });
}

/** A bus as the numbers that get drawn — on the line where that is honest,
 * pointed by the line rather than by the feed. */
const held = bus => {
  const spot = bus.onLine ?? bus.center;
  return { lng: spot[0], lat: spot[1], heading: bus.heading };
};

/**
 * How bright a dot is, by how long since it last changed.
 *
 * Monotonic — later is always fainter — but front loaded, so a dot stops
 * looking authoritative within seconds of its fix.
 */
function brightness(fix, now) {
  const since = Math.max(now - fix.heard, 0);
  return FADE_FLOOR + (1 - FADE_FLOOR) * Math.pow(2, -since / FADE_HALF_LIFE_MS);
}

/**
 * Whether the line being drawn has reached this bus yet.
 *
 * True of everything when no sweep is running, which is nearly always. A bus
 * with no place along the line waits for the end rather than standing on road
 * that has not been drawn yet.
 */
const reached = bus =>
  revealed === null || (Number.isFinite(bus.along) && bus.along <= revealed);

function paint(map) {
  const source = map.getSource(SOURCE);
  if (!source) return;

  const now = performance.now();
  const features = [];

  for (const [id, bus] of latest) {
    const fix = fixes.get(id);
    if (!fix || !reached(bus)) continue;

    const at = fix.reported;

    features.push({
      type: 'Feature',
      properties: {
        // Carried so a tap can answer without going back to the feed. A
        // feature's properties are the only thing a click event hands over.
        plate: bus.plate,
        bearing: at.heading ?? 0,
        aimed: at.heading === undefined ? 0 : 1,
        fade: brightness(fix, now),
        speed: Number.isFinite(bus.speed) ? bus.speed : null
      },
      geometry: { type: 'Point', coordinates: [at.lng, at.lat] }
    });
  }

  source.setData({ type: 'FeatureCollection', features });

  // The label goes where its bus went. A bus that has left the feed takes its
  // label with it rather than leaving it hanging over empty road.
  if (!labelled) return;

  const fix = fixes.get(labelled);
  if (!fix || !latest.has(labelled)) return clearBusLabel();

  label?.setLngLat([fix.reported.lng, fix.reported.lat]);

  const ticks = label?.getElement()?.querySelector('.tick');
  if (ticks) ticks.textContent = `${Math.floor((now - fix.heard) / 1000)}s`;
}

/**
 * Redraw the fade until there is nothing left to fade.
 *
 * Opacity only — positions do not move between polls — so once every dot has
 * reached the floor the loop lets go rather than burning frames on a still.
 */
function animate(map) {
  cancelAnimationFrame(frame);
  let painted = 0;

  const step = () => {
    const now = performance.now();

    // The frame is still asked for every time, since rAF is also how this
    // stops itself in a background tab; only the work inside is throttled.
    if (now - painted < PAINT_MS) {
      frame = requestAnimationFrame(step);
      return;
    }
    painted = now;

    paint(map);

    const fading = [...fixes.values()].some(fix => now - fix.heard < FADE_SETTLED_MS);
    if (fading) frame = requestAnimationFrame(step);
  };

  frame = requestAnimationFrame(step);
}

/** Take a new report for one bus: full brightness, at wherever it now says. */
function follow(id, bus, now) {
  fixes.set(id, { at: bus.reportedAt, heard: now, reported: held(bus) });
}

/**
 * Put the buses on the map — which is the open route's, and only those.
 *
 * The filtering is js/transit.js's; this layer draws what it is handed. Dimming
 * every bus in the region to nothing is a slower way of not drawing them.
 *
 * @param {object} map
 * @param {object[]} buses from services/transit.js
 */
export function setBuses(map, buses) {
  const now = performance.now();
  const next = new Map();
  for (const bus of buses) next.set(bus.id, bus);

  // Buses that have gone from the feed stop being drawn from anywhere.
  for (const id of fixes.keys()) {
    if (!next.has(id)) fixes.delete(id);
  }

  for (const [id, bus] of next) {
    const was = fixes.get(id);

    // Only a genuinely new report moves a bus or resets its fade: the feed is
    // polled more often than a bus reports, and treating a repeat as news
    // would leave everything permanently bright.
    if (!was || was.at !== bus.reportedAt) follow(id, bus, now);
  }

  latest = next;

  // Reduced motion keeps the fade — it states certainty rather than moving
  // anything — but in one step per poll rather than a continuous decay.
  if (prefersReducedMotion()) {
    cancelAnimationFrame(frame);
    paint(map);
    return;
  }

  animate(map);
}

/**
 * Draw only the buses the route's line has been drawn past. `head` is metres
 * drawn; null shows everything.
 *
 * A mask over the data, not a smaller set: `latest` and `fixes` keep every bus,
 * so one waiting behind the head keeps the clock it arrived with. Withholding
 * it would delete its fix and re-hear it on arrival, lighting up an old report
 * as fresh.
 *
 * Painted directly; animate()'s throttle would give this sweep a few frames.
 *
 * @param {object} map
 * @param {number|null} head metres of line drawn, or null for all of it
 */
export function revealBuses(map, head) {
  revealed = head;
  paint(map);
}

/**
 * How long each bus has been showing the same fix, in whole seconds.
 *
 * The same clock the fade runs on, so the number climbing and the dot dimming
 * are two readings of one thing and reset together. Counted from when this
 * browser heard the report rather than from the feed's stamp, for the reason
 * in the note on `fixes`.
 */
export function busAges() {
  const now = performance.now();
  const ages = new Map();
  for (const [id, fix] of fixes) ages.set(id, Math.floor((now - fix.heard) / 1000));
  return ages;
}

/** Take every bus off the map and forget what was being drawn. */
export function clearBuses(map) {
  cancelAnimationFrame(frame);
  clearBusLabel();
  latest = new Map();
  fixes = new Map();

  // A mask left armed from an abandoned draw would hide the next route's buses
  // behind a head that had stopped moving.
  revealed = null;

  const source = map.getSource(SOURCE);
  if (source) source.setData(emptyCollection());
}

/**
 * Put a label on one bus, and keep it there while the bus moves.
 *
 * A map label rather than a line in the panel, because the question it answers
 * is about a particular dot on the map, and an answer printed somewhere else
 * makes the reader carry it back. It rides the bus: paint() moves it every
 * frame, so it stays attached to the thing it names rather than to the ground
 * the thing was on when it was tapped.
 *
 * The caller hands over finished strings. This file draws; it does not decide
 * how a speed is worded.
 *
 * @param {object} map
 * @param {string} id the vehicle it belongs to
 * @param {{plate: string, detail: string}} said
 */
export function labelBus(map, id, said) {
  if (!label) {
    label = new maplibregl.Popup({
      closeButton: false,
      closeOnClick: true,
      className: 'bus-label',
      offset: 16,
      maxWidth: 'none'
    });
    label.on('close', () => { labelled = null; });
  }

  const box = document.createElement('div');

  const plate = document.createElement('strong');
  plate.textContent = said.plate;
  box.append(plate);

  if (said.detail) {
    const detail = document.createElement('span');
    detail.textContent = said.detail;
    box.append(detail);
  }

  labelled = id;

  // Its own element, because paint() rewrites it four times a second while
  // the rest of the label stands still.
  const ticks = document.createElement('span');
  ticks.className = 'tick';
  box.append(ticks);

  const fix = fixes.get(id);

  label.setDOMContent(box);
  if (fix) label.setLngLat([fix.reported.lng, fix.reported.lat]);
  label.addTo(map);
}

/** Take the label off, if there is one. */
export function clearBusLabel() {
  labelled = null;
  label?.remove();
}

/**
 * A tap on a bus.
 *
 * One layer, not the drawn ones: the invisible circle covers every bus
 * whichever mark it is wearing at this zoom.
 */
export function onBusPick(map, handler) {
  map.on('click', HIT_LAYER, event => {
    const feature = event.features?.[0];
    if (!feature) return;
    handler(feature.properties, feature.geometry.coordinates);
  });

  map.on('mouseenter', HIT_LAYER, () => { map.getCanvas().style.cursor = 'pointer'; });
  map.on('mouseleave', HIT_LAYER, () => { map.getCanvas().style.cursor = ''; });
}
