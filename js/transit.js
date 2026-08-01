/**
 * Live buses: the server's files in, dots on the map and a list in the console
 * out.
 *
 * Its own file because `ui/` displays and `map/` draws, and neither knows
 * about the other; this holds both ends.
 *
 * The phone asks one server, this app's own (services/live.js). What is known
 * arrives in three steps and nothing waits for the next: the routes of a
 * region the moment regions.json lands, how many buses each has with the
 * summary, and an open route's buses and waits with its own file — its line a
 * beat later, the first time that direction is opened.
 */

import { MESSAGES, FLY } from './config.js';
import { boundsOf, inBox } from './lib/geo.js';
import { readRegions, routeList, openRoute, busesGoing, troubledFeeds, staleMinutes } from './lib/live.js';
import { createLive } from './services/live.js';
import { maplibregl, BUS, setLineGeometry, setShineGeometry } from './map/create.js';
import { flyToPlace } from './map/fly.js';
import { drawRoute, startRouteShine, cancelRouteDraw } from './map/route-draw.js';
import { setBuses, clearBuses, revealBuses, labelBus, clearBusLabel,
         busAges } from './map/buses.js';
import { setStops, revealStops, chooseStop } from './map/stops.js';
import { say } from './ui/status.js';
import { routePadding, cameraOffset } from './ui/layout.js';
import { standAside } from './ui/sheet.js';
import * as panel from './ui/transit.js';

/** How long to wait before asking again for regions that did not load. */
const RETRY_MS = 10000;

/**
 * What the status line says about one route.
 *
 * Shared by the tap that opens a route and every poll after it, or the poll
 * replaces "171: 5 running" with a network-wide count half a minute later —
 * the panel losing interest in what the reader just asked about.
 */
const tally = (route, going) => {
  if (going.length) return `${route.code}: ${going.length} running.`;
  return route.scheduled
    ? `${route.code} — timetable times. No live buses right now.`
    : `${route.code} — no buses reporting right now.`;
};

/** "1 bus", "12 buses": the count of one is the common sight late at night. */
const fleetOf = count => count === 1 ? '1 bus' : `${count} buses`;

/**
 * Which networks are not giving live data, as one sentence for under the list.
 *
 * Named, because "live data is unavailable" with Penang's buses moving on
 * screen would read as a lie: it is one network's, and the rider needs to
 * know which.
 */
function banner(feeds) {
  if (!feeds.length) return '';
  const names = feeds.map(feed => feed.name);
  const which = names.length > 1
    ? `${names.slice(0, -1).join(', ')} and ${names[names.length - 1]}`
    : names[0];
  const down = feeds.some(feed => feed.state === 'down');
  return down
    ? `Live data for ${which} buses is unavailable right now. Timetable times are shown instead.`
    : `Live data for ${which} buses is delayed right now.`;
}

/**
 * Put a bus route on the map, with its buses and stops picked up as the drawing
 * passes them.
 *
 * Buses and stops are already placed along that same line to the metre, so
 * handing them the head is all it takes.
 */
const revealAlong = (map, head) => {
  revealBuses(map, head);
  revealStops(map, head);
};

function traceBusLine(map, way) {
  cancelRouteDraw(BUS);

  const line = way?.line;

  // Before the line, so the head has something to arrive at on its first
  // frame. An empty list is how a direction with none clears the last one.
  setStops(map, way?.stops ?? []);

  if (!(line?.length > 1)) {
    setLineGeometry(map, BUS, null);
    setShineGeometry(map, BUS, null);
    revealAlong(map, null);
    return;
  }

  const geometry = { type: 'LineString', coordinates: line };

  drawRoute(map, geometry, { into: BUS, onHead: head => revealAlong(map, head) })
    .then(() => {
      // The line is up, so there is no longer anything behind the head.
      revealAlong(map, null);
      startRouteShine(map, geometry, { into: BUS });
    });
}

/** The direction currently on screen, or null for a route with no line at all. */
const shownWay = route =>
  route?.ways?.[panel.openWay()] ?? route?.ways?.[0] ?? null;

export class Buses {
  #map;
  #live;
  #regions = [];
  #region = null;
  #watcher = null;

  /** The newest summary of the region, and the list made from it. */
  #summary = null;
  #routes = [];

  /** Whether the list has been put in running-first order for this region. */
  #ordered = false;

  /** The open route as last built from its file, or null. */
  #open = null;

  /** The coordinate list currently traced, so a poll can tell it apart. */
  #drawn = null;

  /** Whether the camera has been fitted to the open route's line yet. */
  #framed = false;

  /** When the newest file on screen was written, epoch seconds. */
  #heardAt = 0;

  /**
   * The one-second beat that advances the counters.
   *
   * Separate from the poll because it counts the gap between polls: a number
   * that only moved when a report landed would read 0 throughout.
   */
  #ticker = null;

  /**
   * Which region the answers belong to. A fetch is slow and a region chip a
   * fast tap, so one answer can land after the reader has moved to another
   * city.
   */
  #run = 0;

  constructor(map, live = createLive()) {
    this.#map = map;
    this.#live = live;
  }

  /**
   * Start watching, over whatever the map is looking at — or over `looking`,
   * when the caller holds a fresher answer than the camera does, such as a
   * location fix the map has not flown to yet.
   *
   * The camera is left alone either way: the app opens on the peninsula
   * overview, which already holds both networks, and the caller decides
   * whether anywhere is worth flying to instead.
   *
   * @returns {Promise<boolean>} whether `looking` sits inside a network
   */
  async show(looking = this.#map.getCenter().toArray()) {
    say(MESSAGES.busesLoading);

    try {
      const read = readRegions(await this.#live.loadRegions());
      this.#regions = read.regions;
      panel.setRegions(read.regions);
      panel.credit(read.attribution);
    } catch {
      // Nothing to draw a list from yet. Say so, and ask again shortly: the
      // app is a shell until this one file arrives.
      say(MESSAGES.busesDown);
      setTimeout(() => this.show(looking), RETRY_MS);
      return false;
    }

    if (!this.#regions.length) {
      say(MESSAGES.busesDown);
      return false;
    }

    const found = this.#regions.find(region => inBox(region.box, looking)) ?? null;
    this.#region = found ?? this.#regions[0];
    this.#start();
    return !!found;
  }

  /** Show a different place's buses. */
  setRegion(id) {
    if (id === this.#region?.id) return;

    this.#region = this.#regions.find(region => region.id === id) ?? this.#regions[0];

    panel.resetRoutes();
    clearBuses(this.#map);
    this.#clearLine();
    this.#open = null;

    // Asked for the other place by name, so go and show it.
    this.#frame();
    this.#start();
  }

  /**
   * A route was tapped in the list.
   *
   * `opened` is false when the tap closed the row, which is the gesture for
   * "show me everything again".
   */
  pickRoute(route, opened) {
    // A label naming a bus on the route being left would be answering a
    // question about a dot that is no longer drawn.
    clearBusLabel();
    this.#clearLine();
    clearBuses(this.#map);
    this.#open = null;
    this.#framed = false;

    if (!opened) {
      this.#announce();
      return;
    }

    // Its file is fetched now rather than at the next tick; until it lands the
    // row already says how many are running.
    say(route.count ? `${route.code}: ${fleetOf(route.count)} running.` : `${route.code}…`);
    this.#watcher?.refresh();
  }

  /**
   * Draw the other direction of the open route.
   *
   * The camera stays: the two directions are the same corridor, so refitting
   * would cost an animation to move a few metres — and pull anyone who zoomed
   * in to compare them straight back out.
   */
  flipWay() {
    const route = this.#open;
    const way = shownWay(route);
    if (!way) return;

    // Line and buses turn together: the two directions are run by different
    // buses, so leaving the dots would put one fleet on the other's line.
    const going = busesGoing(route, panel.openWay());

    clearBusLabel();
    traceBusLine(this.#map, way);
    this.#drawn = way.line;
    setBuses(this.#map, going);
    panel.tick(busAges());

    // The other direction's line may not have been fetched yet.
    if (!way.line.length) this.#watcher?.refresh();

    say(way.to
      ? `${route.code} → ${way.to}: ${going.length} running.`
      : tally(route, going));
  }

  /**
   * A tap on a bus: which bus, how fast, and a look at it.
   *
   * The plate is the only thing a rider can check against the vehicle in front
   * of them. Answered on the map beside the dot, not in the panel, which made
   * the reader carry it back across the screen to the bus they were looking
   * at. Short flight, deliberately: the subject is moving, and a long one
   * lands where it used to be.
   */
  showVehicle(bus, center) {
    if (!bus) return;

    labelBus(this.#map, bus.plate, {
      plate: bus.plate || 'Bus',
      detail: Number.isFinite(bus.speed) ? `${Math.round(bus.speed)} km/h` : ''
    });

    if (center) {
      flyToPlace(this.#map, center, { ...FLY.toBus, offset: cameraOffset() });
    }
  }

  /**
   * A tap on a stop: say which one, in the list that names them.
   *
   * The map has the place, the console has the name, and the reader tapped the
   * half that cannot answer — so the answer appears in the other one.
   */
  showStop(stop) {
    const index = Number(stop?.index);
    if (!Number.isInteger(index)) return;

    chooseStop(this.#map, index);
    panel.markStop(index);
  }

  /**
   * A press on a stop in the list: go and look at it.
   *
   * Marked but not scrolled: the row is already under the reader's finger.
   */
  goToStop(index) {
    const stop = shownWay(this.#open)?.stops?.[index];
    if (!stop) return;

    chooseStop(this.#map, index);
    panel.markStop(index, { scroll: false });

    // Off the screen first, or the flight lands behind a full-height sheet.
    standAside();

    // The flight lands on the drawn bead, not the roadside pole it stands for;
    // a stop the timetable never placed has neither, and nowhere to fly to.
    const target = stop.onLine ?? stop.center;
    if (target.every(Number.isFinite)) {
      flyToPlace(this.#map, target, { ...FLY.toStop, offset: cameraOffset() });
    }

    say(stop.name);
  }

  #start() {
    const run = ++this.#run;
    const region = this.#region;

    clearInterval(this.#ticker);
    this.#ticker = setInterval(() => this.#tick(), 1000);

    this.#watcher?.stop();
    this.#summary = null;
    this.#heardAt = 0;
    this.#ordered = false;

    panel.showRegion(region);
    panel.busNote('');
    say(MESSAGES.busesLoading);

    // The timetable's routes at once: a list to search before any bus is known.
    this.#routes = routeList(region, null);
    panel.updateRoutes(this.#routes);

    this.#watcher = this.#live.watch(region.id, {
      route: () => panel.openRoute(),
      onSummary: summary => {
        if (run !== this.#run) return;
        this.#summarised(summary);
      },
      onRoute: (file, routeId) => {
        if (run !== this.#run) return;
        this.#routed(file, routeId, run);
      },
      onTrouble: () => {
        if (run !== this.#run) return;
        // Only complain with nothing on screen: a dropped poll with buses
        // already drawn would replace a useful map with an alarming sentence.
        // The tick says how old the picture is once it is worth saying.
        if (!this.#summary) say(MESSAGES.busesDown);
      }
    });
  }

  /** The region's summary landed: counts for the list, and which feeds are well. */
  #summarised(summary) {
    this.#summary = summary;
    this.#heardAt = Math.max(this.#heardAt, summary?.generated_at ?? 0);
    this.#routes = routeList(this.#region, summary);

    panel.busNote(banner(troubledFeeds(this.#region, summary)));
    this.#render();
    if (!panel.openRoute()) this.#announce();
  }

  /** The open route's file landed: its buses and waits, and its line if new. */
  async #routed(file, routeId, run) {
    const listed = this.#routes.find(route => route.id === routeId);
    if (!listed) return;

    // No file means nothing is running on it; its line and stops still come
    // from the geometry its listing names.
    const names = (file?.directions?.length ? file.directions : listed.ways)
      .map(direction => direction.geometry);
    const geometry = await this.#live.loadGeometry(names);

    // The reader may have closed the route, or changed city, while the line
    // was being fetched.
    if (run !== this.#run || panel.openRoute() !== routeId) return;

    this.#heardAt = Math.max(this.#heardAt, file?.generated_at ?? 0);
    this.#open = openRoute(listed, file, geometry);
    this.#render();

    const way = shownWay(this.#open);
    const going = busesGoing(this.#open, panel.openWay());

    if (!this.#framed) {
      // The line is the better frame when there is one; without it the buses
      // are the only honest thing to aim at.
      const coords = way?.line.length ? way.line : going.map(bus => bus.center);
      if (coords.length) {
        this.#framed = true;
        // Flat and north-up: the tilt belongs to the resting orbit, and an
        // open route is a working view.
        this.#map.fitBounds(
          boundsOf(coords, maplibregl.LngLatBounds),
          { ...FLY.fitRoute, padding: routePadding(), pitch: 0, bearing: 0 }
        );
      }
    }

    say(way || going.length ? tally(this.#open, going) : MESSAGES.busesRouteBare);
  }

  /** The status line with no route open: how many are running, and what next. */
  #announce() {
    if (!this.#summary) return;
    const running = this.#routes.reduce((sum, route) => sum + route.count, 0);
    say(running
      ? `${fleetOf(running)} running in ${this.#region.name}. Tap a route to see them.`
      : MESSAGES.busesNone);
  }

  /** Draw the list, and the open route's buses and line, as they now stand. */
  #render() {
    const open = this.#open;

    // The first counts move the running routes to the top, once, unless the
    // reader has already opened one: after that the rows stay where a thumb
    // expects them.
    const reorder = !this.#ordered && !!this.#summary && !panel.openRoute();
    if (this.#summary) this.#ordered = true;

    panel.updateRoutes(this.#routes.map(route =>
      open && route.id === open.id ? { ...open, count: route.count, scheduled: route.scheduled } : route),
      { reorder });

    if (!open || panel.openRoute() !== open.id) return;

    // The chosen route's buses, and nothing else: every bus in a city is
    // identical marks answering no question.
    setBuses(this.#map, busesGoing(open, panel.openWay()));
    panel.tick(busAges());

    // Only a changed line is redrawn, or the animation restarts under the
    // reader every poll.
    const way = shownWay(open);
    if (way && way.line !== this.#drawn && way.line.length) {
      traceBusLine(this.#map, way);
      this.#drawn = way.line;
    } else if (way && !way.line.length && this.#drawn === null) {
      setStops(this.#map, way.stops);
    }
  }

  /** Once a second: the counters, and how old the picture is if it is old. */
  #tick() {
    panel.tick(busAges());
    const minutes = staleMinutes(this.#heardAt, Date.now() / 1000);
    panel.stale(minutes === null ? ''
      : `Offline or out of date: showing buses from ${minutes} min ago.`);
  }

  /** Descend onto the whole region, padded to clear the console. */
  #frame() {
    const [west, south, east, north] = this.#region.box;
    const box = new maplibregl.LngLatBounds([west, south], [east, north]);

    const fitted = this.#map.cameraForBounds(box, { padding: routePadding() });
    if (!fitted) return;

    flyToPlace(this.#map, fitted.center.toArray(), {
      zoom: fitted.zoom,
      duration: FLY.toRegion.duration
    });
  }

  #clearLine() {
    traceBusLine(this.#map, null);
    this.#drawn = null;
  }
}
