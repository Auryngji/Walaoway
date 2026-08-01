export function bindHud({ onLocate, onGlobe }) {
  document.getElementById('locate').addEventListener('click', onLocate);
  document.getElementById('globe').addEventListener('click', onGlobe);
}
