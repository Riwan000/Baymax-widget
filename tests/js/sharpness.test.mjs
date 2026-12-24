// Drawing more coarsely while the camera moves, and only then.
import assert from "node:assert/strict";
import { test } from "node:test";
import { LEVELS, createSharpness } from "../../companion/dashboard/static/world/sharpness.js";

const COARSEST = LEVELS.at(-1);
const SLOW = 1 / 20;
// One drawn frame, and the refresh that came `wait` seconds later.
const frame = (sharpness, wait, { gap = wait, turning = true } = {}) => {
  const share = sharpness.next(gap, turning);
  sharpness.waited(wait);
  return share;
};
const run = (sharpness, frames, wait, options) => {
  let last;
  for (let i = 0; i < frames; i++) last = frame(sharpness, wait, options);
  return last;
};
const settle = sharpness => run(sharpness, 5, 1 / 60, { gap: 0.07, turning: false });

test("a PC that keeps up always gets the full picture, on any screen", () => {
  for (const hertz of [50, 60, 75, 90, 100, 144, 240]) assert.equal(run(createSharpness(), 200, 1 / hertz), 1, hertz);
});

test("waiting for a slow hand is not a slow PC", () => {
  const sharpness = createSharpness();
  for (let i = 0; i < 100; i++) {
    assert.equal(frame(sharpness, 1 / 60, { gap: 0.045 }), 1);
    assert.equal(frame(sharpness, 1 / 60, { gap: 0.045, turning: false }), 1);
  }
});

test("a slow one gets a coarser picture, but never below the last level", () => {
  const sharpness = createSharpness();
  assert.equal(run(sharpness, 5, SLOW), LEVELS[1]);
  assert.equal(run(sharpness, 100, SLOW), COARSEST);
});

test("it goes back to full shortly after the camera stops", () => {
  const sharpness = createSharpness();
  run(sharpness, 50, SLOW);
  assert.equal(sharpness.next(0.07, false), COARSEST, "not between two steps of the wheel");
  assert.ok(sharpness.pending());
  assert.equal(settle(sharpness), 1);
  assert.ok(!sharpness.pending());
});

test("a hiccup, or slow frames with the camera at rest, change nothing", () => {
  const sharpness = createSharpness();
  run(sharpness, 10, 1 / 60);
  frame(sharpness, 0.25);
  assert.equal(run(sharpness, 10, 1 / 60), 1);
  settle(sharpness);
  run(sharpness, 50, 0.25, { turning: false });
  assert.equal(frame(sharpness, 1 / 60), 1);
});

test("the next movement starts where the last one ended, and climbs back on any screen once there is room", () => {
  for (const hertz of [50, 60, 75, 90, 144]) {
    const sharpness = createSharpness();
    run(sharpness, 50, SLOW);
    settle(sharpness);
    assert.equal(frame(sharpness, 1 / hertz), COARSEST);
    run(sharpness, 20, 1 / hertz);
    sharpness.next(1, false);
    assert.equal(frame(sharpness, 1 / hertz), LEVELS.at(-2), hertz);
  }
});
