import assert from 'node:assert/strict';
import test from 'node:test';

import { createLive } from '../js/services/live.js';
import { LIVE } from '../js/config.js';

/** A server, a clock, timers and a tab, all of them the test's to move. */
function world() {
  const calls = [];
  const answers = new Map();
  const timers = [];
  let clock = 0;
  let hidden = false;
  let wake = null;

  return {
    calls,
    answer: (path, value) => answers.set(path, value),
    deps: {
      get: async path => {
        calls.push(path);
        const value = answers.get(path);
        if (value instanceof Error) throw value;
        if (value === undefined) throw Object.assign(new Error('Service: HTTP 404'), { status: 404 });
        return typeof value === 'function' ? value() : value;
      },
      now: () => clock,
      setTimer: (fn, ms) => { timers.push({ fn, at: clock + ms }); return timers.length; },
      clearTimer: id => { if (timers[id - 1]) timers[id - 1].fn = null; },
      page: { hidden: () => hidden, onVisible: handler => { wake = handler; return () => { wake = null; }; } },
      random: () => 0.5  // no jitter
    },
    /** Let every pending promise settle. */
    settle: () => new Promise(resolve => setImmediate(resolve)),
    /** Move the clock on and run the timers that come due. */
    async advance(ms) {
      clock += ms;
      for (const timer of timers) {
        if (timer.fn && timer.at <= clock) { const fn = timer.fn; timer.fn = null; fn(); }
      }
      await this.settle();
    },
    hide() { hidden = true; },
    show() { hidden = false; wake?.(); }
  };
}

const watching = (w, regionId, route = () => null) => {
  const seen = { summaries: [], routes: [], trouble: [] };
  const live = createLive(w.deps);
  const watcher = live.watch(regionId, {
    route,
    onSummary: summary => seen.summaries.push(summary),
    onRoute: (file, id) => seen.routes.push([id, file]),
    onTrouble: err => seen.trouble.push(err.message)
  });
  return { live, watcher, seen };
};

test('a region is asked for at once, then every half minute', async () => {
  const w = world();
  w.answer('penang/summary.json', { routes: [] });
  const { seen } = watching(w, 'penang');

  await w.settle();
  assert.deepEqual(w.calls, ['penang/summary.json']);

  await w.advance(LIVE.refreshMs - 1);
  assert.equal(w.calls.length, 1);
  await w.advance(1);
  assert.equal(w.calls.length, 2);
  assert.equal(seen.summaries.length, 2);
});

test('an open route is fetched with the summary, and named safely', async () => {
  const w = world();
  w.answer('penang/summary.json', { routes: [] });
  w.answer('penang/routes/unlisted-T110B.json', { route: { code: 'T110B' } });
  const { seen } = watching(w, 'penang', () => 'unlisted-T110B');

  await w.settle();
  assert.deepEqual(w.calls.sort(), ['penang/routes/unlisted-T110B.json', 'penang/summary.json']);
  assert.deepEqual(seen.routes, [['unlisted-T110B', { route: { code: 'T110B' } }]]);
});

test('no file for a route is an answer, not a failure', async () => {
  const w = world();
  w.answer('penang/summary.json', { routes: [] });
  const { seen } = watching(w, 'penang', () => 'R12');

  await w.settle();
  assert.deepEqual(seen.routes, [['R12', null]]);
  assert.deepEqual(seen.trouble, []);
});

test('a failed poll reports and keeps going', async () => {
  const w = world();
  w.answer('penang/summary.json', new Error('Request timed out. Try again.'));
  const { seen } = watching(w, 'penang');

  await w.settle();
  assert.deepEqual(seen.trouble, ['Request timed out. Try again.']);

  w.answer('penang/summary.json', { routes: [] });
  await w.advance(LIVE.refreshMs);
  assert.equal(seen.summaries.length, 1);
});

test('a hidden tab does not poll, and asks the moment it is shown', async () => {
  const w = world();
  w.answer('penang/summary.json', { routes: [] });
  watching(w, 'penang');
  await w.settle();

  w.hide();
  await w.advance(LIVE.refreshMs * 3);
  assert.equal(w.calls.length, 1);

  w.show();
  await w.settle();
  assert.equal(w.calls.length, 2);
});

test('an answer for a route the reader has left is dropped', async () => {
  const w = world();
  let open = 'R101';
  w.answer('penang/summary.json', { routes: [] });
  w.answer('penang/routes/R101.json', () => { open = 'R12'; return { route: { code: '101' } }; });
  const { seen } = watching(w, 'penang', () => open);

  await w.settle();
  assert.deepEqual(seen.routes.filter(([id]) => id === 'R101'), []);
});

test('stopping ends the polling', async () => {
  const w = world();
  w.answer('penang/summary.json', { routes: [] });
  const { watcher } = watching(w, 'penang');
  await w.settle();

  watcher.stop();
  await w.advance(LIVE.refreshMs * 2);
  assert.equal(w.calls.length, 1);
});

test('refresh asks now, for the route just opened', async () => {
  const w = world();
  let open = null;
  w.answer('penang/summary.json', { routes: [] });
  w.answer('penang/routes/R101.json', { route: { code: '101' } });
  const { watcher, seen } = watching(w, 'penang', () => open);
  await w.settle();

  open = 'R101';
  watcher.refresh();
  await w.settle();
  assert.deepEqual(seen.routes, [['R101', { route: { code: '101' } }]]);
});

test('regions are kept for five minutes, and a failed refresh keeps the old copy', async () => {
  const w = world();
  w.answer('regions.json', { regions: [{ id: 'penang' }] });
  const live = createLive(w.deps);

  assert.deepEqual(await live.loadRegions(), { regions: [{ id: 'penang' }] });
  await live.loadRegions();
  assert.equal(w.calls.length, 1);

  await w.advance(LIVE.regionsGoodForMs + 1);
  w.answer('regions.json', new Error('offline'));
  assert.deepEqual(await live.loadRegions(), { regions: [{ id: 'penang' }] });
});

test('a first load of regions that fails says so', async () => {
  const w = world();
  w.answer('regions.json', new Error('offline'));
  await assert.rejects(createLive(w.deps).loadRegions(), /offline/);
});

test('geometry is fetched once and kept; one that fails is just missing', async () => {
  const w = world();
  w.answer('static/aaa.json', { line: [[0, 0], [1, 1]] });
  const live = createLive(w.deps);

  const first = await live.loadGeometry(['static/aaa.json', 'static/gone.json', null]);
  assert.deepEqual([...first.keys()], ['static/aaa.json']);

  await live.loadGeometry(['static/aaa.json']);
  assert.deepEqual(w.calls.filter(path => path === 'static/aaa.json').length, 1);
});
