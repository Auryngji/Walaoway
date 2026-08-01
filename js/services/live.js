/**
 * The worker's files: what to ask for, how often, and what to keep when an
 * answer does not come.
 *
 * The phone talks to one server, this app's own. It never calls data.gov.my:
 * the worker does that once for everybody, inside the upstream limit, and
 * writes small files (worker/README.md has their format). So there is no rate
 * limit to tiptoe around here and no timetable to unpack, only three kinds of
 * file on three different clocks:
 *
 *   regions.json       routes and directions; changes about daily
 *   static/{hash}.json one direction's line and stops; never changes
 *   summary and route  rewritten after every poll; asked for every half minute
 *
 * A failed fetch is silence, not an emptying: whoever is watching keeps what
 * they last drew and is told, so the screen can say how old it is.
 */

import { DATA_URL, LIVE } from '../config.js';
import { request } from './request.js';

const fetchFile = path => request(`${DATA_URL}/${path}`, { timeoutMs: LIVE.timeoutMs });

/** The page's visibility, as the two things a poller needs from it. */
const thisPage = {
  hidden: () => typeof document !== 'undefined' && document.hidden,
  onVisible(handler) {
    if (typeof document === 'undefined') return () => {};
    const wake = () => { if (!document.hidden) handler(); };
    document.addEventListener('visibilitychange', wake);
    return () => document.removeEventListener('visibilitychange', wake);
  }
};

/**
 * @param {object} [deps] everything that touches the outside, so a test can
 *        stand in for the network, the clock, the timers and the tab
 */
export function createLive({
  get = fetchFile,
  now = () => Date.now(),
  setTimer = (fn, ms) => setTimeout(fn, ms),
  clearTimer = id => clearTimeout(id),
  page = thisPage,
  random = Math.random
} = {}) {
  let regions = null;
  let regionsAt = 0;
  let regionsLoading = null;

  /** Kept for good: a geometry file is named by its content's hash. */
  const geometry = new Map();

  /**
   * regions.json, from memory while it is recent. A refresh that fails falls
   * back to the copy held; only a first load with nothing to fall back on
   * rejects.
   */
  function loadRegions() {
    if (regions && now() - regionsAt < LIVE.regionsGoodForMs) return Promise.resolve(regions);
    regionsLoading ??= get('regions.json')
      .then(file => { regions = file; regionsAt = now(); return file; })
      .catch(err => { if (regions) return regions; throw err; })
      .finally(() => { regionsLoading = null; });
    return regionsLoading;
  }

  /**
   * The geometry files named, fetching the ones not yet held. One that fails
   * is simply missing from the answer: the route still lists its stops, and
   * the line arrives on a later poll.
   *
   * @param {string[]} names e.g. "static/5f0c2e….json"
   * @returns {Promise<Map<string, object>>} every file held, old and new
   */
  async function loadGeometry(names) {
    const wanted = [...new Set(names.filter(name => name && !geometry.has(name)))];
    await Promise.all(wanted.map(name =>
      get(name).then(file => geometry.set(name, file)).catch(() => {})));
    return geometry;
  }

  /**
   * Poll one region until told to stop: its summary every time, and the open
   * route's file when there is one.
   *
   * Paused while the tab is hidden and refreshed the moment it comes back: a
   * backgrounded tab polling is somebody's data allowance spent on a map
   * nobody is looking at. A little jitter keeps a crowd of phones from
   * arriving in step.
   *
   * @param {string} regionId
   * @param {object} handlers
   * @param {() => string|null} handlers.route the open route's id, asked each poll
   * @param {(summary: object) => void} handlers.onSummary
   * @param {(file: object|null, routeId: string) => void} handlers.onRoute
   *        null when the server has nothing to show for that route
   * @param {(err: Error) => void} handlers.onTrouble
   * @returns {{stop: () => void, refresh: () => void}}
   */
  function watch(regionId, { route = () => null, onSummary, onRoute, onTrouble }) {
    let stopped = false;
    let timer = null;
    let running = false;
    let again = false;

    const later = () => {
      clearTimer(timer);
      if (stopped) return;
      timer = setTimer(poll, LIVE.refreshMs + (random() * 2 - 1) * LIVE.jitterMs);
    };

    async function poll() {
      if (stopped || page.hidden()) return;
      if (running) { again = true; return; }

      running = true;
      const routeId = route();
      try {
        const [summary, file] = await Promise.all([
          get(`${regionId}/summary.json`),
          routeId
            ? get(`${regionId}/routes/${encodeURIComponent(routeId)}.json`)
                // No file is an answer: the route has nothing to show now.
                .catch(err => { if (err?.status === 404) return null; throw err; })
            : undefined
        ]);
        if (stopped) return;
        onSummary(summary);
        // Only if the reader has not moved on while the answer was coming.
        if (routeId && route() === routeId) onRoute(file, routeId);
      } catch (err) {
        if (!stopped) onTrouble(err);
      } finally {
        running = false;
        if (again) { again = false; poll(); } else later();
      }
    }

    const unlisten = page.onVisible(poll);
    poll();

    return {
      stop() {
        stopped = true;
        clearTimer(timer);
        unlisten();
      },
      /** Ask now rather than at the next tick: a route was just opened. */
      refresh: poll
    };
  }

  return { loadRegions, loadGeometry, watch };
}
