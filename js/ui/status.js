const el = document.getElementById('status-text');

/**
 * Put one line of prose in front of the user.
 *
 * The element is a live region, so writing to it is not free: a screen reader
 * speaks whatever lands there, and the poll re-sends the same tally every
 * twenty seconds. Saying the same thing twice out loud is worse than saying
 * it once, so an unchanged message is not written at all.
 */
export const say = text => {
  if (el.textContent === text) return;
  el.textContent = text;
};
