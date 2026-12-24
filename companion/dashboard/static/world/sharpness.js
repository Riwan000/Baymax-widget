// How finely to draw while the camera moves. No Three.js and no DOM.
//
// A large window is slow because of its pixels, not because of what stands in
// it: every one is drawn, then copied to the page. Nobody sees fine detail in a
// moving picture, but everybody sees it stutter.

export const LEVELS = [1, 0.75, 0.55];
// A refresh this late means the frame before it was too much for the PC. No
// screen is this slow by itself.
const LATE = 0.028;
// This close to the screen's own pace there may be room for a finer level.
const ON_TIME = 1.3;
const SIXTY_HZ = 0.0185;
// Enough frames to tell a slow PC from one hiccup.
const SAMPLE = 4;
// The steps of one turn of a mouse wheel are less than this apart.
const SETTLE = 0.2;

export function createSharpness() {
  // Kept between movements, so only the first one has to stutter to find it.
  let level = 0;
  let moving = false;
  let still = 0;
  let waits = [];
  let refresh = Infinity;

  function rest() {
    const onTime = Math.max(SIXTY_HZ, refresh * ON_TIME);
    if (moving && waits.length === SAMPLE && Math.max(...waits) <= onTime) level = Math.max(0, level - 1);
    moving = false;
    waits = [];
  }

  return {
    // The share of full sharpness to draw the next frame at. `dt` is the time
    // since the last one.
    next(dt, turning) {
      still = turning ? 0 : still + dt;
      if (turning) moving = true;
      else if (still >= SETTLE) rest();
      return moving ? LEVELS[level] : 1;
    },
    // How long the screen's next refresh took to come after a drawn frame. Not
    // the time between two drawn frames, as it first was: in a slow drag that
    // is mostly waiting for the mouse, and it blurred the picture on a fast PC.
    waited(seconds) {
      if (!moving) return;
      refresh = Math.min(refresh, seconds);
      waits = [...waits.slice(1 - SAMPLE), seconds];
      const typical = [...waits].sort((a, b) => a - b)[SAMPLE / 2];
      if (waits.length < SAMPLE || typical <= LATE || level === LEVELS.length - 1) return;
      level += 1;
      waits = [];
    },
    // True while the picture still has to be drawn again in full. The page keeps
    // asking for refreshes meanwhile, or there would be nothing to time.
    pending: () => moving,
  };
}
