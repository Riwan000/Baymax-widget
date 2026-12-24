// Drawing more coarsely while the camera moves, and only then.
import assert from "node:assert/strict";
import { test } from "node:test";
import { LEVELS, createSharpness } from "../../companion/dashboard/static/world/sharpness.js";

const FAST = 1 / 60;
const SLOW = 1 / 20;
const run = (sharpness, frames, dt, turning = true) => {
  let last;
  for (let i = 0; i < frames; i++) last = sharpness.next(dt, turning);
  return last;
};

test("a PC that keeps up always gets the full picture", () => {
  assert.equal(run(createSharpness(), 200, FAST), 1);
});

test("a slow one gets a coarser picture, but never below the last level", () => {
  const sharpness = createSharpness();
  assert.equal(run(sharpness, 5, SLOW), LEVELS[1]);
  assert.equal(run(sharpness, 100, SLOW), LEVELS.at(-1));
});

test("it goes back to full shortly after the camera stops", () => {
  const sharpness = createSharpness();
  run(sharpness, 50, SLOW);
  assert.equal(sharpness.next(0.07, false), LEVELS.at(-1), "not between two steps of the wheel");
  assert.ok(sharpness.pending());
  assert.equal(run(sharpness, 3, 0.07, false), 1);
  assert.ok(!sharpness.pending());
});

test("one hiccup or a long rest changes nothing", () => {
  const sharpness = createSharpness();
  run(sharpness, 10, FAST);
  sharpness.next(0.25, true);
  assert.equal(run(sharpness, 10, FAST), 1);
  run(sharpness, 5, 0.25, false);
  assert.equal(sharpness.next(0.25, true), 1);
  assert.equal(run(sharpness, 10, FAST), 1);
});

test("the next movement starts where the last one ended, and climbs back once there is room", () => {
  const sharpness = createSharpness();
  run(sharpness, 50, SLOW);
  run(sharpness, 5, 0.07, false);
  assert.equal(sharpness.next(0.07, true), LEVELS.at(-1));
  run(sharpness, 20, FAST);
  run(sharpness, 5, 0.07, false);
  assert.equal(sharpness.next(0.07, true), LEVELS.at(-2));
});
