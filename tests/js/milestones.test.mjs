// When the World celebrates, and above all when it must not.
import assert from "node:assert/strict";
import { test } from "node:test";
import { WORK_SECONDS, createMilestones } from "../../companion/dashboard/static/world/milestones.js";

const project = (stage, over = {}) => ({
  id: "a", slot: 0, stage: { id: stage, source: "harness" }, seenStage: null, sessions: [], ...over,
});
const at = (generatedAt, ...projects) => ({ generatedAt, projects });
const ups = result => result.levelUps.map(p => `${p.id}${p.stage.id}`);

test("a project that reaches a new stage is celebrated once", () => {
  const milestones = createMilestones();
  assert.deepEqual(milestones.observe(at(0, project(6))), { levelUps: [], seen: { a: 6 }, finished: [] });
  const reached = milestones.observe(at(2, project(7)));
  assert.deepEqual(ups(reached), ["a7"]);
  assert.deepEqual(reached.seen, { a: 7 });
  // The service may not have saved it yet, or have failed to.
  assert.deepEqual(milestones.observe(at(4, project(7, { seenStage: 6 }))), { levelUps: [], seen: {}, finished: [] });
});

test("a stage reached while the page was closed is celebrated on the next visit", () => {
  assert.deepEqual(ups(createMilestones().observe(at(0, project(8, { seenStage: 6 })))), ["a8"]);
  assert.deepEqual(ups(createMilestones().observe(at(0, project(8, { seenStage: 8 })))), []);
});

test("a stage nobody has set is no milestone, before or after", () => {
  const milestones = createMilestones();
  const guess = { stage: { id: 7, source: "default" } };
  assert.deepEqual(milestones.observe(at(0, project(5))).seen, { a: 5 });
  assert.deepEqual(milestones.observe(at(2, project(7, guess))), { levelUps: [], seen: {}, finished: [] });
  assert.deepEqual(ups(milestones.observe(at(4, project(5)))), []);
  const unknown = createMilestones();
  unknown.observe(at(0, project(7, guess)));
  assert.deepEqual(ups(unknown.observe(at(2, project(8)))), []);
});

test("a project sent back a stage is remembered there, and celebrated when it is through again", () => {
  const milestones = createMilestones();
  milestones.observe(at(0, project(8)));
  const back = milestones.observe(at(2, project(6)));
  assert.deepEqual([ups(back), back.seen], [[], { a: 6 }]);
  assert.deepEqual(ups(milestones.observe(at(4, project(7)))), ["a7"]);
});

test("sessions without a project have no stage to reach", () => {
  assert.deepEqual(createMilestones().observe(at(0, project(0, { slot: null, stage: null }))).seen, {});
});

const agent = (state, host = "claude") => project(6, { sessions: [{ id: "s", state, host }] });
const finishes = (...steps) => {
  const milestones = createMilestones();
  return steps.map(([time, state, host]) => milestones.observe(at(time, agent(state, host))).finished.length);
};

test("finishing a longer piece of work is applauded once, a quick answer is not", () => {
  assert.deepEqual(finishes([0, "running"], [WORK_SECONDS, "done"], [WORK_SECONDS + 2, "done"]), [0, 1, 0]);
  assert.deepEqual(finishes([0, "running"], [WORK_SECONDS - 1, "done"]), [0, 0]);
  assert.deepEqual(finishes([0, "done"]), [0]);
});

test("waiting for approval is part of the work, and giving up is not finishing", () => {
  assert.deepEqual(finishes([0, "running"], [50, "permission"], [70, "editing"], [80, "done"]), [0, 0, 0, 1]);
  assert.deepEqual(finishes([0, "running"], [90, "stale"], [100, "done"]), [0, 0, 0]);
  assert.deepEqual(finishes([0, "running"], [90, "idle"]), [0, 0]);
});

test("OpenCode only ever goes quiet, which counts as finished", () => {
  assert.deepEqual(finishes([0, "running", "opencode"], [90, "idle", "opencode"], [92, "idle", "opencode"]), [0, 1, 0]);
});
