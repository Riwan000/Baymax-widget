import assert from "node:assert/strict";
import test from "node:test";

import {
  BUILDING_SPACING, ringCapacity, slotPlace, visibleLabels, worldRadius,
} from "../../companion/dashboard/static/world/layout.js";
import {
  byLabelPriority, diffWorld, frameRate, summarize,
} from "../../companion/dashboard/static/world/state.js";

const project = (id, over = {}) => ({
  id, name: id, type: "default", slot: 0, state: "offline", lastUsedAt: 0, sessions: [],
  stage: { id: 7, progress: 0.5, source: "default" }, ...over,
});

test("120 buildings never overlap", () => {
  const places = Array.from({ length: 120 }, (_, slot) => slotPlace(slot));
  for (let i = 0; i < places.length; i++) {
    for (let j = i + 1; j < places.length; j++) {
      const gap = Math.hypot(places[i].x - places[j].x, places[i].z - places[j].z);
      assert.ok(gap > BUILDING_SPACING * 0.95, `${i} and ${j} are ${gap} apart`);
    }
  }
});

test("rings fill from the inside and the world grows with them", () => {
  assert.equal(slotPlace(ringCapacity(0) - 1).ring, 0);
  assert.equal(slotPlace(ringCapacity(0)).ring, 1);
  assert.ok(worldRadius([0]) < worldRadius([0, 40]));
  assert.ok(worldRadius([]) > 0);
});

test("a diff separates new, reshaped, updated and removed projects", () => {
  const first = diffWorld(new Map(), { projects: [project("a"), project("b"), project("c")] });
  assert.equal(first.added.length, 3);
  const second = diffWorld(first.next, { projects: [
    project("a", { state: "running" }),
    project("b", { stage: { id: 8, progress: 1, source: "harness" } }),
    project("d"),
  ] });
  assert.deepEqual(second.updated.map(p => p.id), ["a"]);
  assert.deepEqual(second.reshaped.map(p => p.id), ["b"]);
  assert.deepEqual(second.added.map(p => p.id), ["d"]);
  assert.deepEqual(second.removed, ["c"]);
});

test("unsorted sessions are counted but get no building", () => {
  const model = { projects: [
    project("a", { sessions: [{ state: "permission" }, { state: "idle" }] }),
    project("unsorted", { slot: null, stage: null, sessions: [{ state: "running" }] }),
  ] };
  assert.equal(diffWorld(new Map(), model).added.length, 1);
  assert.deepEqual(summarize(model), { projects: 1, working: 1, blocked: 1 });
});

test("a blocked project wins a contested label spot", () => {
  const ranked = [
    project("quiet", { lastUsedAt: 9 }), project("blocked", { state: "permission" }),
  ].sort(byLabelPriority);
  const shown = visibleLabels(ranked.map(p => ({ id: p.id, x: 0, y: 0, width: 50, height: 20 })));
  assert.deepEqual([...shown], ["blocked"]);
});

test("drawing slows down unfocused and stops when hidden", () => {
  assert.equal(frameRate({ hidden: true, focused: true, busy: true }), null);
  assert.equal(frameRate({ hidden: false, focused: true, busy: true }), 30);
  assert.equal(frameRate({ hidden: false, focused: false, busy: true }), 15);
  assert.equal(frameRate({ hidden: false, focused: true, busy: false }), 0);
});
