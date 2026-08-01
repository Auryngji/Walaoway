/**
 * Where the worker's files are served: this app's own server. The phone
 * never calls data.gov.my; the worker does, once for everybody, inside the
 * upstream limit of four requests a minute.
 */
export const DATA_URL = '/data/v1';

/**
 * How the phone asks for those files.
 *
 * `refreshMs` is half a minute because the worker rewrites them about once a
 * minute per feed and Caddy lets them be held for 15 seconds: asking sooner
 * mostly fetches the same bytes. `jitterMs` spreads a crowd of phones that
 * opened the app in the same second.
 */
export const LIVE = {
  refreshMs: 30000,
  jitterMs: 3000,
  timeoutMs: 8000,

  // regions.json changes when a timetable does, about daily.
  regionsGoodForMs: 5 * 60 * 1000
};

/**
 * The map itself: tiles from this app's own tile server, built by
 * deploy/build-data.sh. Everything the phone fetches comes from one origin.
 */
export const BASEMAP_STYLE = '/basemap/style.json';

/**
 * Where the app opens and returns to: Peninsular Malaysia from over the
 * Strait, tilted east, with both bus networks on screen. The globe it
 * replaced was a flight nobody asked for — every route this app knows is on
 * this one peninsula, so the resting view is the peninsula.
 *
 * Also the pose the camera orbits from; see map/orbit.js.
 */
export const INITIAL_VIEW = {
  center: [101.35, 4.9],
  zoom: 7.4,
  pitch: 58,
  bearing: 108
};

/**
 * The resting camera's slow turn. Degrees per second, so the pace survives
 * any frame rate; a full circle in about five minutes reads as drift rather
 * than as a carousel.
 */
export const ORBIT = { degreesPerSecond: 1.2 };

/**
 * How far in the camera may go, and why it is not MapLibre's own 22.
 *
 * The vector tiles stop at z14 and the road centreline is simplified to about
 * ten metres there. The route line has no such ceiling — full-precision GTFS
 * shapes, nothing simplifying them — so past z14 one layer keeps sharpening
 * while the other does not, and the line visibly leaves the road it is on.
 */
export const MAX_ZOOM = 19;

// The brand's orange, from assets/logo-lockup.svg; the ribbon's core a
// lighter run of the same flame, riding on the glow.
export const ROUTE_COLOR = '#ff6b00';
export const ROUTE_CORE_COLOR = '#ff9a45';

export const FLY = {
  toOverview: { duration: 2600 },
  toUser:   { zoom: 15, duration: 6200 },

  // Onto a whole bus network. No zoom of its own — the altitude comes from
  // the region's own box, so each arrives at the size it actually is.
  toRegion: { duration: 3200 },

  // Onto one bus: close enough to see which road, and short, because the
  // thing being flown to is moving and a long flight lands behind it.
  toBus:    { zoom: 16.5, duration: 1400 },

  // Onto one stop: closer than a search result, because which side of the road
  // is half of what a rider needs. The long duration is affordable where
  // toBus's is not — a stop does not move away from the flight.
  toStop:   { zoom: 17, duration: 2400 },
  fitRoute: { duration: 2000 }
};

export const ROUTE_DRAW = { duration: 2200 };

/**
 * The light that runs along a drawn line, every so often.
 *
 * It says which way the route goes. That is the whole of its job — the line
 * itself is a shape and a shape has no direction, so without this a rider
 * looking at the 640 on screen cannot tell Pasar Seni from Sri Manja without
 * reading the heading above the list.
 *
 * It used to cross the whole route in 900ms, which is a flash. A flash is
 * legible as "something happened" and not as "it went that way": the eye needs
 * to actually follow the thing to read a direction off it, and smooth pursuit
 * wants something closer to two or three seconds across a screen. At 2800 it is
 * followable, and it is slower than the draw that precedes it (2200) on purpose
 * — the draw has the growing line behind it giving the eye somewhere to be,
 * where this is one lit stretch on a line that is already finished.
 *
 * `length` is how much of the route the comet spans. Longer reads as motion and
 * shorter as a spark, and the gradient does the rest: see the shine layer in
 * map/create.js, where it fades from nothing at the tail to white at the head,
 * so even a still frame of it points somewhere.
 *
 * `interval` is left where it was. At the new duration it is lit for under
 * three seconds in every eight, which is a heartbeat rather than a strobe.
 */
export const ROUTE_SHINE = { duration: 2800, interval: 8000, length: 0.16 };

export const MESSAGES = {
  locating:      'Getting your location…',
  located:       'Found you.',

  // Only the first of the three is anything the user did, so each gets its own
  // sentence: sending someone in a basement to a permission setting that is
  // already on is worse than saying nothing. The vague one is for a browser
  // that reports no reason at all.
  locationDenied:'Location blocked. Allow it in site settings, or use https.',
  locationLost:  'Your device could not get a fix. Try again outside or by a window.',
  locationSlow:  'Locating took too long. Try again, or move somewhere with open sky.',
  locationFailed:'Could not get your location. Try again shortly.',
  noGeolocation: 'This browser has no location access.',
  noMapLibre:    'vendor/maplibre-gl.js not found — check the vendor folder.',

  // Buses. Said only while there is nothing on screen: a dropped poll with
  // buses already drawn keeps them, and says how old they are instead.
  busesLoading:  'Finding buses…',
  // With the operating hours, so a visitor at 1am reads a quiet network
  // rather than a broken app.
  busesNone:     'No buses reporting right now. Most routes run from about 6am to 11:30pm.',
  busesDown:     'Cannot reach the bus data. Trying again shortly.',
  busesRouteBare:'This route has no line or buses to show right now.'
};
