// How finely to draw while the camera moves. No Three.js and no DOM.
//
// A large window is slow because of its pixels, not because of what stands in
// it: every one is drawn, then copied to the page. Nobody sees fine detail in a
// moving picture, but everybody sees it stutter.

export const LEVELS = [1, 0.75, 0.55];
// Slower than about 36 frames per second.
const SLOW = 0.028;
// As fast as the screen goes, give or take: there may be room for more.
const QUICK = 0.0185;
// Enough frames to tell a slow PC from one hiccup.
const SAMPLE = 4;
// The steps of one turn of a mouse wheel are less than this apart.
const SETTLE = 0.2;

export function createSharpness() {
  // Kept between movements, so only the first one has to stutter to find it.
  let level = 0;
  let moving = false;
  let still = 0;
  let times = [];

  // `dt` is how long the last frame took. Returns the share of full sharpness.
  function next(dt, turning) {
    if (!turning) {
      still += dt;
      if (moving && still < SETTLE) return LEVELS[level];
      if (moving && times.length === SAMPLE && Math.max(...times) < QUICK) level = Math.max(0, level - 1);
      moving = false;
      times = [];
      return 1;
    }
    still = 0;
    // The first gap is how long the camera stood still, not a slow frame.
    if (moving) times = [...times.slice(1 - SAMPLE), dt];
    moving = true;
    const typical = [...times].sort((a, b) => a - b)[SAMPLE / 2];
    if (times.length === SAMPLE && typical > SLOW && level < LEVELS.length - 1) {
      level += 1;
      times = [];
    }
    return LEVELS[level];
  }

  // True while the picture still has to be drawn again in full.
  return { next, pending: () => moving };
}
