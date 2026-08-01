/**
 * Five seconds is not a taste decision. The OSM attribution guidelines let a
 * credit that is already on screen fade behind an icon — on map interaction,
 * on a dismiss, or after five seconds — but they do not let it start behind
 * one: "the attribution format should not require individuals to interact
 * with the map to see the attribution". Shorten this and the credit stops
 * counting as one.
 */
const SETTLE_MS = 5000;

const EXPANDED = 'maplibregl-compact-show';
const USER_INPUT = ['dragstart', 'click', 'wheel'];

/**
 * Let the credit settle into its ⓘ once it has had its five seconds.
 *
 * The clock starts when the strip is actually on screen, not when the map is
 * built: the credit is empty until the style reports its sources, so on a slow
 * connection a timer started at construction could expire before anyone saw it.
 *
 * @param {object} map
 */
export function settleAttribution(map) {
  const credit = map.getContainer().querySelector('.maplibregl-ctrl-attrib');
  if (!credit) return;

  let timer = null;

  const stop = () => {
    clearTimeout(timer);
    watcher.disconnect();
    for (const event of USER_INPUT) map.off(event, collapse);
  };

  /** The state MapLibre's own toggle leaves behind: `open` set, show class off. */
  const collapse = () => {
    if (!credit.classList.contains(EXPANDED)) return;
    credit.setAttribute('open', '');
    credit.classList.remove(EXPANDED);
    stop();
  };

  const arm = () => {
    if (timer || !credit.classList.contains(EXPANDED)) return;
    timer = setTimeout(collapse, SETTLE_MS);
  };

  const watcher = new MutationObserver(arm);
  watcher.observe(credit, { attributes: true, attributeFilter: ['class'] });
  for (const event of USER_INPUT) map.on(event, collapse);
  arm();
}
