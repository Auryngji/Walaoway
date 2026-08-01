import { MESSAGES, FLY, INITIAL_VIEW } from './config.js';
import { say } from './ui/status.js';
import { bindHud } from './ui/hud.js';
import { bindSheet } from './ui/sheet.js';
import { bindTransit } from './ui/transit.js';
import { createMap, applySky, addWorldOverview, addLineLayers, BUS } from './map/create.js';
import { settleAttribution } from './map/attribution.js';
import { applyGreyscale, hideOnewayArrows, thinBasemap } from './map/greyscale.js';
import { flyToPlace, returnToOverview } from './map/fly.js';
import { startOrbit } from './map/orbit.js';
import { addHereLayer, showHere } from './map/here.js';
import { addBusLayers, onBusPick, BUS_HIT_LAYER } from './map/buses.js';
import { addStopLayers, onStopPick } from './map/stops.js';
import { Buses } from './transit.js';
import { cameraOffset } from './ui/layout.js';
import { mayLocateOnOpen } from './location-permission.js';

if (typeof window.maplibregl === 'undefined') {
  say(MESSAGES.noMapLibre);
  throw new Error('MapLibre missing');
}

window.addEventListener('error', e => say('Error: ' + e.message));

// The splash's timeline is css/splash.css's; this only clears the node away
// once the exit animation says it is done, so nothing sits over the map.
const splash = document.getElementById('splash');
splash?.addEventListener('animationend', event => {
  if (event.animationName === 'splash-out') splash.remove();
});

const map = createMap('map');
settleAttribution(map);

const buses = new Buses(map);

map.on('style.load', () => {
  map.setProjection({ type: 'globe' });
  applyGreyscale(map);
  hideOnewayArrows(map);
  thinBasemap(map);
  applySky(map);
  addWorldOverview(map);

  addLineLayers(map, BUS);

  // Over the bus line they sit on, under the buses: a bead marking where some
  // bus stops does not cover the vehicles themselves.
  addStopLayers(map);
  addHereLayer(map);

  // The buses above everything: they are the only thing moving.
  addBusLayers(map);
  onBusPick(map, (bus, center) => buses.showVehicle(bus, center));

  // Wired after the buses so the layer it stands aside for exists to be asked
  // about. A finger covers both on a busy route, and the bus wins.
  onStopPick(map, stop => buses.showStop(stop), { yieldTo: [BUS_HIT_LAYER] });
});

let here = null;
let heardAt = 0;

/**
 * How long a fix may stand in for the present one. Long enough that opening
 * the app does not set off a permission prompt each time, short enough that
 * the spot shown is still one the user can see and correct.
 */
const FIX_GOOD_FOR_MS = 2 * 60 * 1000;

/**
 * Which message a failure earns, by GeolocationPositionError.code. Kept beside
 * the ask because that is the only place the codes mean anything.
 */
const TROUBLE = {
  1: MESSAGES.locationDenied,  // PERMISSION_DENIED
  2: MESSAGES.locationLost,    // POSITION_UNAVAILABLE
  3: MESSAGES.locationSlow     // TIMEOUT
};

/**
 * The user's position if the browser will give it up, null otherwise.
 *
 * It resolves to a coordinate or null and nothing richer, because callers test
 * it for truthiness and an object saying "no fix" would read as one. Why it
 * failed goes to `onFail`, which keeps it on the call that asked.
 */
function myLocation({ maxAgeMs = FIX_GOOD_FOR_MS, onFail } = {}) {
  if (here && Date.now() - heardAt < maxAgeMs) return Promise.resolve(here);
  if (!navigator.geolocation) return Promise.resolve(null);

  return new Promise(resolve => navigator.geolocation.getCurrentPosition(
    position => resolve(rememberPosition(position)),
    error => {
      onFail?.(error ? error.code : null);
      resolve(null);
    },
    // The same bargain one level down: inside the window the browser may
    // answer from its own reading rather than waking the GPS.
    { enableHighAccuracy: true, timeout: 8000, maximumAge: maxAgeMs }
  ));
}

function rememberPosition(position) {
  here = [position.coords.longitude, position.coords.latitude];
  heardAt = position.timestamp || Date.now();
  showHere(map, here);
  return here;
}

bindSheet();

bindTransit({
  onRegion: id => buses.setRegion(id),
  onRoute: (route, opened) => buses.pickRoute(route, opened),
  onFlip: () => buses.flipWay(),
  onStop: index => buses.goToStop(index)
});

/**
 * The buses are the app, so they start with it. A fix the browser already
 * holds says whose buses to show and where to fly; without one, or with one
 * outside every network, the camera rests on the peninsula overview and
 * turns slowly until somebody wants it.
 */
const start = async () => {
  const found = await mayLocateOnOpen() ? await myLocation() : null;
  const homed = await buses.show(found ?? undefined);
  if (found && homed) {
    flyToPlace(map, found, { ...FLY.toUser, offset: cameraOffset() });
    return;
  }
  startOrbit(map);
};
if (map.loaded()) start();
else map.once('load', start);

bindHud({
  // The flight itself fires movestart, which is how any running orbit ends;
  // it starts again only once the pose is back.
  onGlobe: async () => {
    await returnToOverview(map, INITIAL_VIEW, FLY.toOverview);
    startOrbit(map);
  },

  onLocate: async () => {
    if (!navigator.geolocation) return say(MESSAGES.noGeolocation);
    say(MESSAGES.locating);
    // Locate asks where you are now, so a fix from earlier in the ride is
    // not an answer to it however fresh the cache is.
    let refusal = null;
    const found = await myLocation({ maxAgeMs: 0, onFail: code => { refusal = code; } });
    if (!found) return say(TROUBLE[refusal] || MESSAGES.locationFailed);
    flyToPlace(map, found, { ...FLY.toUser, offset: cameraOffset() });
    say(MESSAGES.located);
  }
});
