import assert from 'node:assert/strict';
import test from 'node:test';

import {
  byCode, readRegions, routeList, troubledFeeds, openRoute, busesGoing,
  stopsWithBuses, wait, wayEnds, staleMinutes
} from '../js/lib/live.js';

// The worker's files, as worker/publish.py writes them.
const REGIONS = {
  generated_at: 1790740000,
  attribution: 'Data: Prasarana via data.gov.my (CC BY 4.0)',
  display: { fade_half_life_s: 10, fade_floor: 0.25, hide_after_s: 600, max_eta_min: 25 },
  regions: [{
    id: 'penang', name: 'Penang', bounds: [100.14, 5.07, 100.6, 5.69], center: [100.37, 5.38],
    feeds: [{ id: 'rapid-bus-penang', name: 'Rapid Penang' }],
    routes: [
      { id: 'R101', code: '101', name: '', feed: 'rapid-bus-penang', directions: [
        { direction_id: '0', headsign: 'JETI - TELUK BAHANG', origin: 'Jeti', destination: 'Teluk Bahang', via: '', geometry: 'static/aaa.json' },
        { direction_id: '1', headsign: 'TELUK BAHANG - JETI', origin: 'Teluk Bahang', destination: 'Jeti', via: '', geometry: 'static/bbb.json' }
      ] },
      { id: 'R12', code: '12', name: '', feed: 'rapid-bus-penang', directions: [] },
      { id: 'R401', code: '401', name: '', feed: 'rapid-bus-penang', directions: [] }
    ]
  }]
};

const SUMMARY = {
  generated_at: 1790740060, region: 'penang',
  feeds: { 'rapid-bus-penang': { name: 'Rapid Penang', state: 'live', reason: '' } },
  routes: [
    { id: 'R101', code: '101', feed: 'rapid-bus-penang', vehicles: 3, scheduled: false, unlisted: false },
    { id: 'unlisted-T110B', code: 'T110B', feed: 'rapid-bus-penang', vehicles: 2, scheduled: false, unlisted: true }
  ]
};

// A straight line east along the equator: 0.01 degrees is about 1113 m.
const GEOMETRY = new Map([['static/aaa.json', {
  line: [[0, 0], [0.03, 0]],
  stops: [
    { stop_id: 'A', name: 'Jeti', lat: 0.0001, lon: 0, dist_along_m: 0 },
    { stop_id: 'B', name: 'Komtar', lat: 0.0001, lon: 0.01, dist_along_m: 1113.2 },
    { stop_id: 'X', name: 'Off the line', lat: null, lon: null, dist_along_m: null },
    { stop_id: 'C', name: 'Teluk Bahang', lat: -0.0001, lon: 0.03, dist_along_m: 3339.6 }
  ]
}]]);

const ROUTE = {
  generated_at: 1790740060, feed_state: 'live',
  attribution: 'Data: Prasarana via data.gov.my (CC BY 4.0)',
  route: { id: 'R101', code: '101', name: '', feed: 'rapid-bus-penang' },
  directions: [
    {
      direction_id: '0', headsign: 'JETI - TELUK BAHANG', destination: 'Teluk Bahang', geometry: 'static/aaa.json',
      vehicles: [
        { id: 'PLV2', plate: 'PLV2', lat: 0.0002, lon: 0.02, bearing: 90, dist_along_m: 2226.4, speed_mps: 10, data_age_s: 40, matched_by: 'trip' },
        { id: 'PLV1', plate: 'PLV1', lat: 0.0002, lon: 0.005, bearing: 90, dist_along_m: 556.6, speed_mps: null, data_age_s: 55, matched_by: 'route' }
      ],
      stops: [
        { stop_id: 'A', name: 'Jeti', eta: [] },
        { stop_id: 'B', name: 'Komtar', eta: [{ vehicle_id: 'PLV1', minutes: 2, type: 'live', basis: 'learned' }] },
        { stop_id: 'X', name: 'Off the line', eta: [] },
        { stop_id: 'C', name: 'Teluk Bahang', eta: [{ vehicle_id: 'PLV2', minutes: 0, type: 'live', basis: 'speed' }] }
      ]
    },
    { direction_id: '1', headsign: 'TELUK BAHANG - JETI', destination: 'Jeti', geometry: 'static/bbb.json', vehicles: [], stops: [
      { stop_id: 'C', name: 'Teluk Bahang', eta: [{ vehicle_id: null, minutes: 12, type: 'scheduled', basis: 'timetable' }] }
    ] }
  ],
  unplaced_vehicles: [
    { id: 'PLV9', plate: 'PLV9', lat: 5.5, lon: 100.4, bearing: 12, dist_along_m: null, speed_mps: null, data_age_s: 20, matched_by: 'trip' }
  ]
};

const region = () => readRegions(REGIONS).regions[0];
const listed = () => routeList(region(), SUMMARY).find(route => route.id === 'R101');
const opened = () => openRoute(listed(), ROUTE, GEOMETRY);

test('route codes sort the way people read them', () => {
  const codes = ['100', '12', 'T114', 'T20', '401', 'P102'].map(code => ({ code }));
  assert.deepEqual(codes.sort(byCode).map(item => item.code), ['12', '100', '401', 'P102', 'T20', 'T114']);
});

test('regions carry their box, feeds, display settings and the credit line', () => {
  const { regions, display, attribution } = readRegions(REGIONS);
  assert.deepEqual(regions[0].box, [100.14, 5.07, 100.6, 5.69]);
  assert.deepEqual(regions[0].feeds, [{ id: 'rapid-bus-penang', name: 'Rapid Penang' }]);
  assert.equal(display.hide_after_s, 600);
  assert.equal(attribution, 'Data: Prasarana via data.gov.my (CC BY 4.0)');
  assert.deepEqual(readRegions(null).regions, []);
});

test('the route list puts running routes first, then reads like a timetable', () => {
  const list = routeList(region(), SUMMARY);
  assert.deepEqual(list.map(route => [route.code, route.count, route.unlisted]),
    [['101', 3, false], ['T110B', 2, true], ['12', 0, false], ['401', 0, false]]);
});

test('before the summary lands, every timetabled route is listed with no buses', () => {
  const list = routeList(region(), null);
  assert.deepEqual(list.map(route => [route.code, route.count]), [['12', 0], ['101', 0], ['401', 0]]);
});

test('only feeds that are down or degraded need a banner', () => {
  assert.deepEqual(troubledFeeds(region(), SUMMARY), []);
  const down = { ...SUMMARY, feeds: { 'rapid-bus-penang': { state: 'down' } } };
  assert.deepEqual(troubledFeeds(region(), down), [{ id: 'rapid-bus-penang', name: 'Rapid Penang', state: 'down' }]);
  const night = { ...SUMMARY, feeds: { 'rapid-bus-penang': { state: 'off_hours' } } };
  assert.deepEqual(troubledFeeds(region(), night), []);
});

test('an open route has its line, its stops along it, and both ends named', () => {
  const route = opened();
  const [out, back] = route.ways;

  assert.equal(route.feedState, 'live');
  assert.deepEqual(out.line, [[0, 0], [0.03, 0]]);
  assert.deepEqual(out.stops.map(stop => stop.name), ['Jeti', 'Komtar', 'Off the line', 'Teluk Bahang']);
  assert.deepEqual(out.stops.map(stop => stop.at), [0, 1113.2, undefined, 3339.6]);

  // The pole keeps its own place; the bead rides the line.
  assert.deepEqual(out.stops[1].center, [0.01, 0.0001]);
  assert.ok(Math.abs(out.stops[1].onLine[0] - 0.01) < 1e-5 && out.stops[1].onLine[1] === 0);
  assert.ok(Number.isNaN(out.stops[2].center[0]));
  assert.equal(out.stops[2].onLine, undefined);

  assert.deepEqual(wayEnds(route, 0), { from: 'Jeti', to: 'Teluk Bahang', via: '' });
  assert.deepEqual(wayEnds(route, 1), { from: 'Teluk Bahang', to: 'Jeti', via: '' });

  // The other direction's geometry has not arrived: stops by name, no line yet.
  assert.deepEqual(back.line, []);
  assert.deepEqual(back.stops.map(stop => stop.name), ['Teluk Bahang']);
});

test('a route with no file still has its line and stops, every wait a dash', () => {
  const route = openRoute(listed(), null, GEOMETRY);
  const [out, back] = route.ways;

  assert.deepEqual(out.line, [[0, 0], [0.03, 0]]);
  assert.deepEqual(out.stops.map(stop => [stop.name, wait(stop).text]),
    [['Jeti', '—'], ['Komtar', '—'], ['Off the line', '—'], ['Teluk Bahang', '—']]);
  assert.equal(out.to, 'Teluk Bahang');
  assert.deepEqual(back.stops, []);   // its geometry has not been fetched
  assert.deepEqual(route.live, []);
  assert.equal(route.feedState, null);
});

test('buses ride the line when placed, and say when they reported', () => {
  const route = opened();
  const placed = route.live.find(item => item.id === 'PLV2');
  const stray = route.live.find(item => item.id === 'PLV9');

  assert.equal(placed.way, 0);
  assert.equal(placed.along, 2226.4);
  assert.ok(Math.abs(placed.onLine[0] - 0.02) < 1e-5 && placed.onLine[1] === 0);
  assert.equal(placed.heading, 90);
  assert.equal(placed.speed, 36);                 // 10 m/s, in the label's km/h
  assert.equal(placed.reportedAt, 1790740060 - 40);

  assert.equal(stray.way, -1);
  assert.deepEqual(stray.center, [100.4, 5.5]);
  assert.equal(stray.onLine, undefined);
  assert.equal(stray.heading, undefined);         // a bus off the line is pointed nowhere
  assert.equal(route.count, 3);
});

test('a bus the server could not place shows in either direction', () => {
  const route = opened();
  assert.deepEqual(busesGoing(route, 0).map(item => item.id), ['PLV2', 'PLV1', 'PLV9']);
  assert.deepEqual(busesGoing(route, 1).map(item => item.id), ['PLV9']);
});

test('buses are slotted between the stop they passed and the next', () => {
  const route = opened();
  const items = stopsWithBuses(route.ways[0], busesGoing(route, 0));
  assert.deepEqual(items.map(item => item.kind === 'stop' ? item.stop.name : item.bus.id),
    ['PLV9', 'Jeti', 'PLV1', 'Komtar', 'Off the line', 'PLV2', 'Teluk Bahang']);
  assert.deepEqual(items.filter(item => item.kind === 'stop').map(item => item.index), [0, 1, 2, 3]);
});

test('a direction with no stop list still lists its buses', () => {
  const items = stopsWithBuses({ stops: [] }, [{ id: 'PLV1' }]);
  assert.deepEqual(items, [{ kind: 'bus', bus: { id: 'PLV1' } }]);
});

test('a wait reads as minutes, due, a timetable time, or a frequency', () => {
  const [out, back] = opened().ways;
  assert.deepEqual(wait(out.stops[0]), { text: '—', kind: 'none', minutes: null, basis: null });
  assert.deepEqual(wait(out.stops[1]), { text: '2 min', kind: 'live', minutes: 2, basis: 'learned' });
  assert.deepEqual(wait(out.stops[3]), { text: 'Due', kind: 'live', minutes: 0, basis: 'speed' });
  assert.deepEqual(wait(back.stops[0]), { text: '12 min', kind: 'scheduled', minutes: 12, basis: 'timetable' });

  const frequent = { eta: [{ vehicle_id: null, type: 'scheduled', basis: 'headway', headway_min: 15 }] };
  assert.deepEqual(wait(frequent), { text: 'every 15 min', kind: 'scheduled', minutes: null, basis: 'headway' });
});

test('data is only called stale after two minutes', () => {
  assert.equal(staleMinutes(1000, 1000 + 90), null);
  assert.equal(staleMinutes(1000, 1000 + 125), 2);
  assert.equal(staleMinutes(1000, 1000 + 600), 10);
  assert.equal(staleMinutes(0, 5000), null);
});
