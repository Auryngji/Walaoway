import { BASEMAP_STYLE, INITIAL_VIEW, MAX_ZOOM, ROUTE_COLOR, ROUTE_CORE_COLOR } from '../config.js';
import { emptyCollection } from '../lib/geo.js';
export const maplibregl = window.maplibregl;

/**
 * The one line this map draws: a glow, a core and a shine, built by name so
 * the drawing code and the sources it writes to cannot disagree.
 */
export const BUS = 'bus';

/* Sized against the widened basemap roads, and on the same kind of zoom
   curve: the route is the one thing the reader asked for, so it outweighs
   the ribbon it runs along at every altitude, not only from afar.

   A soft glow under an OPAQUE core, and only the glow is translucent. That
   split is what keeps the warm look without the old white-hot loops: the
   core hides its own overlaps, the shine stays narrow and soft inside it,
   and one moderate coat of pure orange can only deepen where a route
   doubles back, never whiten. */
const zoomed = stops => ['interpolate', ['exponential', 1.4], ['zoom'], ...stops];
const WEIGHT = {
  [BUS]: {
    glow:  zoomed([8, 10, 12, 15, 15.5, 22, 19, 34]),
    blur:  6,
    haze:  0.3,
    core:  zoomed([8, 3, 12, 5.5, 15.5, 9, 19, 15]),
    shine: zoomed([8, 2.2, 12, 3.8, 15.5, 5.5, 19, 9])
  }
};

const lineSource = name => name;
const shineSource = name => `${name}-shine`;
const glowLayer = name => `${name}-glow`;
const coreLayer = name => `${name}-core`;
const shineLayer = name => `${name}-shine`;

export function createMap(container) {
  return new maplibregl.Map({
    container,
    style: BASEMAP_STYLE,
    ...INITIAL_VIEW,
    // Set here rather than left to MapLibre's 22, so every way in — pinch,
    // wheel, keyboard, a flyTo — meets the same ceiling. See MAX_ZOOM.
    maxZoom: MAX_ZOOM,
    // Roomy on purpose. A fast pinch skips the middle zooms, and snapping
    // back out then needs tiles that were never fetched — the default cache
    // is sized to the viewport and has already thrown the coarse ones away,
    // which left one stale street tile floating on nothing. Kept, an
    // ancestor is always on hand to stand in while the right zoom loads.
    // Vector tiles are small; this is a few megabytes of insurance.
    maxTileCacheSize: 256,
    transformRequest: url => url.startsWith('/')
      ? { url: new URL(url, window.location.origin).href }
      : undefined,
    attributionControl: {
      compact: true,
      // The bus data's credit rides with the map's own, so it is on screen
      // wherever a bus is, whatever the panel is showing.
      customAttribution: [
        '<a href="https://maplibre.org/" target="_blank" rel="noopener">MapLibre</a>',
        '<a href="https://data.gov.my/data-catalogue?q=gtfs" target="_blank" rel="noopener">'
          + 'Data: Prasarana via data.gov.my (CC BY 4.0)</a>'
      ]
    }
  });
}
export function applySky(map) {
  map.setSky({
    'sky-color': '#000000',
    'horizon-color': '#39414a',
    'fog-color': '#000000',
    'horizon-fog-blend': 0.55,
    'sky-horizon-blend': 0.45,
    'atmosphere-blend': ['interpolate', ['linear'], ['zoom'], 0, 0.95, 5, 0.55, 9, 0]
  });
}

export function addWorldOverview(map) {
  const detailZoom = 6;
  const before = map.getStyle().layers.find(layer => layer.type !== 'background')?.id;

  for (const layer of map.getStyle().layers) {
    if (layer.type === 'background') continue;
    map.setLayerZoomRange(
      layer.id,
      Math.max(layer.minzoom ?? 0, detailZoom),
      layer.maxzoom ?? 24
    );
  }

  map.addSource('world-overview', {
    type: 'geojson',
    data: new URL('/assets/world.geojson', window.location.origin).href
  });
  map.addLayer({
    id: 'world-borders',
    type: 'line',
    source: 'world-overview',
    maxzoom: detailZoom,
    paint: { 'line-color': '#3a4249', 'line-width': 0.7 }
  }, before);
}

/**
 * A glow, a core and a shine, for one named line.
 *
 * @param {object} map
 * @param {string} name BUS
 */
export function addLineLayers(map, name) {
  const weight = WEIGHT[name];

  map.addSource(lineSource(name), { type: 'geojson', data: emptyCollection() });

  // lineMetrics is what makes `line-progress` mean anything, and only the
  // shine needs it: it costs a distance measurement per feature at load, and
  // the flat-coloured line underneath would pay for nothing.
  map.addSource(shineSource(name), {
    type: 'geojson', data: emptyCollection(), lineMetrics: true
  });

  map.addLayer({
    id: glowLayer(name), type: 'line', source: lineSource(name),
    layout: { 'line-cap': 'round', 'line-join': 'round' },
    paint: {
      'line-color': ROUTE_COLOR,
      'line-opacity': weight.haze,
      'line-width': weight.glow,
      'line-blur': weight.blur
    }
  });

  map.addLayer({
    id: coreLayer(name), type: 'line', source: lineSource(name),
    layout: { 'line-cap': 'round', 'line-join': 'round' },
    paint: { 'line-color': ROUTE_CORE_COLOR, 'line-width': weight.core }
  });

  /**
   * The travelling light, as a comet rather than a bar.
   *
   * It exists to say which way the route runs, and an evenly lit stretch says no
   * such thing — freeze it and it points nowhere. Fading from nothing at the
   * tail to white at the head puts the direction in the drawing itself, so the
   * movement only confirms what a still frame already said.
   *
   * `line-progress` runs 0 to 1 along the feature, and the feature is the comet
   * rather than the route, so the gradient travels with it.
   *
   * No line-color: line-gradient replaces it, and both would be two answers to
   * one question with only one read.
   */
  map.addLayer({
    id: shineLayer(name), type: 'line', source: shineSource(name),
    layout: { 'line-cap': 'round', 'line-join': 'round' },
    paint: {
      'line-gradient': ['interpolate', ['linear'], ['line-progress'],
        0,    'rgba(255, 255, 255, 0)',
        0.45, 'rgba(255, 255, 255, 0.18)',
        0.8,  'rgba(255, 255, 255, 0.5)',
        1,    'rgba(255, 255, 255, 0.8)'],
      'line-width': weight.shine,
      'line-blur': 2
    }
  });
}

const setOn = (map, source, geometry) => {
  const held = map.getSource(source);
  if (!held) return;
  held.setData(geometry
    ? { type: 'Feature', properties: {}, geometry }
    : emptyCollection());
};

export const setLineGeometry = (map, name, geometry) =>
  setOn(map, lineSource(name), geometry);

export const setShineGeometry = (map, name, geometry) =>
  setOn(map, shineSource(name), geometry);
