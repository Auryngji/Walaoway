
const PROPS_BY_TYPE = {
  background:       ['background-color'],
  fill:             ['fill-color', 'fill-outline-color'],
  'fill-extrusion': ['fill-extrusion-color'],
  line:             ['line-color'],
  circle:           ['circle-color', 'circle-stroke-color'],
  symbol:           ['text-color', 'text-halo-color', 'icon-color', 'icon-halo-color']
};
/* The ground is a dark grey rather than black, so the console and the sheet
   sit ON it instead of dissolving into it, and water keeps a breath of blue
   — sampled from the design this build matches. */
const GREY_RULES = {
  'background-color':     () => '#131417',

  'fill-color':           l => /water|ocean|sea|river/i.test(l.id) ? '#16202e'
                             : /building/i.test(l.id)              ? '#17181c'
                             : '#131417',
  'fill-outline-color':   () => '#1e2126',
  'fill-extrusion-color': () => '#191b1f',

  'line-color': l => {
    const sourceLayer = l['source-layer'] || '';
    if (/casing|outline/i.test(l.id))                          return '#131417';
    if (/water/i.test(sourceLayer) || /water/i.test(l.id))     return '#1d2a3c';
    if (/boundary|admin/i.test(sourceLayer + l.id))            return '#1e2126';
    return ['match', ['get', 'class'],
      ['motorway', 'trunk'],                                '#575c64',
      ['primary'],                                          '#474c54',
      ['secondary', 'tertiary'],                            '#383d44',
      ['minor', 'service', 'residential', 'living_street'],  '#2d3138',
      ['path', 'track', 'footway', 'pedestrian'],           '#24282e',
      '#2d3138'];
  },

  'circle-color':        () => '#43474e',
  'circle-stroke-color': () => '#131417',
  'text-color':          () => '#8f959f',
  'text-halo-color':     () => '#131417',
  'icon-color':          () => '#8f959f',
  'icon-halo-color':     () => '#131417'
};
export function applyGreyscale(map) {
  for (const layer of map.getStyle().layers) {
    for (const prop of PROPS_BY_TYPE[layer.type] ?? []) {
      try { map.setPaintProperty(layer.id, prop, GREY_RULES[prop](layer)); }
      catch { }
    }
  }
}

/**
 * The zoom below which a place name has no business on screen.
 *
 * Read off the layer's own filter rather than its id, because the id is the
 * one thing the two basemaps (OpenFreeMap for demo, dark-matter for self) do
 * not share — the OpenMapTiles class names in the filters they do.
 *
 * A layer that also draws cities is left alone whatever else it draws: a
 * floor chosen for its villages would take the cities down with them.
 */
const PLACE_FLOORS = [
  [/\btown\b/i, 9],
  [/\b(?:village|hamlet|suburb|neighbourhood|quarter|isolated_dwelling|island|islet)\b/i, 12.5]
];

/**
 * How much of each road class the altitude deserves.
 *
 * Per feature, not per layer, so a layer mixing classes thins correctly.
 * From the overview the peninsula is a shape with a few faint threads; the
 * full network fades back in on the way down to street level, where the
 * app's own orange line is the only loud thing.
 */
const ROAD_FADE = ['interpolate', ['linear'], ['zoom'],
  6,    ['match', ['get', 'class'], ['motorway', 'trunk'], 0.25, 0],
  9,    ['match', ['get', 'class'], ['motorway', 'trunk'], 0.5, ['primary'], 0.25, 0],
  11,   ['match', ['get', 'class'],
          ['motorway', 'trunk'], 0.75, ['primary'], 0.5,
          ['secondary', 'tertiary'], 0.3, 0.06],
  12.5, ['match', ['get', 'class'],
          ['motorway', 'trunk'], 1, ['primary'], 0.85,
          ['secondary', 'tertiary'], 0.55, 0.25],
  14.5, 1];

/**
 * How wide each road class draws, replacing the basemap's own hairlines.
 *
 * Two regimes on one curve. At altitude the widths are stylized hierarchy —
 * soft ribbons, roughly twice the stock, because a minimal map can give its
 * few things room. From ~15.5 in they bend toward the road's true width on
 * the ground (a carriageway is ten-odd metres, a lane six), so landing on a
 * street feels like arriving at it rather than inflating it: the old curve
 * kept compounding to 70px motorways and 32px lanes at max zoom, and the
 * screen became mostly road. Rails and paths stay thin throughout — context,
 * not the ground the buses run on.
 */
const ROAD_WIDTH = ['interpolate', ['exponential', 1.4], ['zoom'],
  6,  ['match', ['get', 'class'],
        ['motorway', 'trunk'], 1.6, ['primary'], 1.1,
        ['rail', 'transit', 'path', 'track', 'footway', 'pedestrian'], 0.5, 0.8],
  10, ['match', ['get', 'class'],
        ['motorway', 'trunk'], 4.5, ['primary'], 3, ['secondary', 'tertiary'], 2,
        ['rail', 'transit', 'path', 'track', 'footway', 'pedestrian'], 0.8, 1.4],
  13, ['match', ['get', 'class'],
        ['motorway', 'trunk'], 9, ['primary'], 6.5, ['secondary', 'tertiary'], 4.5,
        ['minor', 'service', 'residential', 'living_street'], 3,
        ['rail', 'transit', 'path', 'track', 'footway', 'pedestrian'], 1.2, 2.2],
  15.5, ['match', ['get', 'class'],
        ['motorway', 'trunk'], 12, ['primary'], 9.5, ['secondary', 'tertiary'], 8,
        ['minor', 'service', 'residential', 'living_street'], 6,
        ['rail', 'transit', 'path', 'track', 'footway', 'pedestrian'], 1.8, 4],
  19, ['match', ['get', 'class'],
        ['motorway', 'trunk'], 22, ['primary'], 18, ['secondary', 'tertiary'], 15,
        ['minor', 'service', 'residential', 'living_street'], 11,
        ['rail', 'transit', 'path', 'track', 'footway', 'pedestrian'], 3.5, 8]];

/**
 * Quieten what the greyscale pass alone cannot: how much is drawn at all.
 *
 * Labels for small places wait for the zooms where they answer something,
 * road names wait for street level, shields and house numbers go outright —
 * chrome for a navigation this app no longer does.
 */
export function thinBasemap(map) {
  for (const layer of map.getStyle().layers) {
    const sourceLayer = layer['source-layer'] || '';
    const drawn = layer.id + ' ' + JSON.stringify(layer.filter ?? '');

    try {
      if (layer.type === 'line' && sourceLayer === 'transportation') {
        map.setPaintProperty(layer.id, 'line-opacity', ROAD_FADE);

        // The casings keep their stock width: they wear the ground's colour
        // and a widened fill covers them anyway. Everything else becomes a
        // ribbon, and round ends are what make ribbons meet cleanly.
        if (!/casing|outline/i.test(layer.id)) {
          map.setPaintProperty(layer.id, 'line-width', ROAD_WIDTH);
          map.setLayoutProperty(layer.id, 'line-cap', 'round');
          map.setLayoutProperty(layer.id, 'line-join', 'round');
        }
      }

      if (layer.type !== 'symbol') continue;

      if (sourceLayer === 'housenumber') {
        map.setLayoutProperty(layer.id, 'visibility', 'none');
      }

      if (sourceLayer === 'transportation_name') {
        if (layer.layout?.['icon-image']) {
          map.setLayoutProperty(layer.id, 'visibility', 'none');
        } else {
          map.setLayerZoomRange(layer.id, Math.max(layer.minzoom ?? 0, 13), layer.maxzoom ?? 24);
        }
      }

      if (sourceLayer === 'place' && !/\bcity\b/i.test(drawn)) {
        const floors = PLACE_FLOORS.filter(([test]) => test.test(drawn)).map(([, floor]) => floor);
        if (floors.length) {
          map.setLayerZoomRange(layer.id,
            Math.max(layer.minzoom ?? 0, Math.min(...floors)), layer.maxzoom ?? 24);
        }
      }
    } catch { }
  }
}

/**
 * Whether a layer is the basemap's one-way markers.
 *
 * Asked of the layer rather than looked up by name, because the name is the one
 * thing not guaranteed: a style built by `deploy/` may call them something else
 * and draw the same icon. There are two of them, for `oneway=-1`.
 */
const drawsOneways = layer => {
  if (/oneway/i.test(layer.id)) return true;
  const icon = layer.layout?.['icon-image'];
  return typeof icon === 'string' && /oneway/i.test(icon);
};

/**
 * Take the one-way arrows off the roads.
 *
 * They repeat every couple of hundred pixels along every one-way street, which
 * in a city centre is a screenful of them — on the same roads this app draws
 * live buses on. A bus that is somewhere is information; a road that was
 * one-way when the tile was built is texture.
 *
 * Hidden rather than removed, so it can be switched back on and so a style that
 * never had them is not an error.
 */
export function hideOnewayArrows(map) {
  for (const layer of map.getStyle().layers) {
    if (!drawsOneways(layer)) continue;
    try { map.setLayoutProperty(layer.id, 'visibility', 'none'); }
    catch { }
  }
}
