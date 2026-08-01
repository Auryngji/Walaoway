/**
 * The two things every panel in this directory was writing for itself.
 *
 * Nodes, never markup: names here come off public APIs, and a route called
 * `<img onerror=…>` should be a silly name rather than an afternoon.
 */

const SVG = 'http://www.w3.org/2000/svg';

export function el(tag, className, text) {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

/**
 * One or more paths in the app's thin-stroke icon language.
 *
 * `aria-hidden` is not optional: every one of these sits inside a control that
 * already carries its own label, and a second reading of it is noise.
 */
export function svgIcon(paths, { viewBox = '0 0 24 24', width = '1.8', filled = false } = {}) {
  const svg = document.createElementNS(SVG, 'svg');
  svg.setAttribute('viewBox', viewBox);
  svg.setAttribute('fill', filled ? 'currentColor' : 'none');
  svg.setAttribute('stroke', 'currentColor');
  svg.setAttribute('stroke-width', String(width));
  svg.setAttribute('stroke-linecap', 'round');
  svg.setAttribute('stroke-linejoin', 'round');
  svg.setAttribute('aria-hidden', 'true');

  for (const d of paths) {
    const path = document.createElementNS(SVG, 'path');
    path.setAttribute('d', d);
    svg.appendChild(path);
  }

  return svg;
}
