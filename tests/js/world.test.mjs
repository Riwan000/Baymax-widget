import assert from "node:assert/strict";
import test from "node:test";

import {
  DOOR, MAX_WORKERS, SPOT_X, SPOT_Z, assignSpots, createWalker, goTo, isWalking,
  routeIn, routeOut, routeToDock, routeToWork, walk,
} from "../../companion/dashboard/static/world/crew.js";
import {
  BUILDING_SPACING, ringCapacity, placeLabels, slotPlace, worldRadius,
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

test("the more important label keeps its spot and the other slides clear", () => {
  const ranked = [
    project("quiet", { lastUsedAt: 9 }), project("blocked", { state: "permission" }),
  ].sort(byLabelPriority);
  const box = id => ({ id, x: 0, y: 0, width: 50, height: 20 });
  const shown = placeLabels(ranked.map(p => box(p.id)));
  assert.deepEqual(shown.get("blocked"), { x: 0, y: 0 });
  assert.ok(shown.has("quiet"));
  assert.ok(placeLabels(Array.from({ length: 30 }, (_, i) => box(i))).size < 30);
});

test("labels keep off the workers unless there is nowhere else", () => {
  const label = { id: "a", x: 0, y: 0, width: 50, height: 20 };
  assert.notEqual(placeLabels([label], [{ x: 0, y: 5, width: 10, height: 10, weight: 1 }]).get("a").y, 0);
  assert.equal(placeLabels([label], [{ x: 0, y: 0, width: 900, height: 900, weight: 1 }]).get("a").y, 0);
  const crowd = [
    { x: 0, y: -60, width: 900, height: 118, weight: 10 }, { x: 0, y: 60, width: 900, height: 118, weight: 1 },
  ];
  assert.ok(placeLabels([label], crowd).get("a").y > 0, "covers the ordinary worker, not the blocked one");
});

test("drawing slows down unfocused and stops when hidden", () => {
  assert.equal(frameRate({ hidden: true, focused: true, busy: true }), null);
  assert.equal(frameRate({ hidden: false, focused: true, busy: true }), 30);
  assert.equal(frameRate({ hidden: false, focused: false, busy: true }), 15);
  assert.equal(frameRate({ hidden: false, focused: true, busy: false }), 0);
});

const crew = states => states.map((state, i) => ({ id: `s${i}`, state, startedAt: i }));

test("a session keeps its spot while others come and go", () => {
  const first = assignSpots(new Map(), crew(["running", "idle", "running"]));
  assert.equal(first.hidden, 0);
  const without = crew(["running", "idle", "running"]).filter(s => s.id !== "s0");
  const second = assignSpots(first.spots, [...without, { id: "new", state: "running", startedAt: 9 }]);
  assert.equal(second.spots.get("s1"), first.spots.get("s1"));
  assert.equal(second.spots.get("s2"), first.spots.get("s2"));
  assert.equal(second.spots.get("new"), first.spots.get("s0"));
});

test("only four workers show, and a blocked one is always among them", () => {
  const first = assignSpots(new Map(), crew(["running", "idle", "running", "running"]));
  const { spots, hidden } = assignSpots(first.spots, crew(["running", "idle", "running", "running", "running", "permission"]));
  assert.equal(spots.size, MAX_WORKERS);
  assert.equal(new Set(spots.values()).size, MAX_WORKERS);
  assert.equal(hidden, 2);
  assert.ok(spots.has("s5"));
  assert.ok(!spots.has("s1"));
  const busy = crew(["running", "running", "running", "running", "permission"]);
  assert.ok(assignSpots(assignSpots(new Map(), busy.slice(0, 4)).spots, busy).spots.has("s4"));
});

test("every route is walked to its end, past the others, without overlap", () => {
  for (const spot of SPOT_X.keys()) {
    const others = SPOT_X.map((x, i) => createWalker(x, SPOT_Z)).filter((_, i) => i !== spot);
    const walker = createWalker(DOOR.x, DOOR.z);
    for (const route of [routeIn, routeToDock, routeToWork, routeOut]) {
      goTo(walker, route(spot));
      const end = route(spot).at(-1);
      let seconds = 0;
      while (isWalking(walker) && seconds < 20) {
        walk(walker, others, 1 / 30);
        seconds += 1 / 30;
        const nearest = Math.min(...others.map(o => Math.hypot(o.x - walker.x, o.z - walker.z)));
        assert.ok(nearest > 0.55, `spot ${spot}: ${nearest}`);
      }
      assert.ok(seconds < 8, `spot ${spot} took ${seconds}s`);
      assert.deepEqual([walker.x, walker.z], [end.x, end.z]);
    }
  }
});

test("a long frame cannot throw a walker past its target", () => {
  const walker = createWalker(0, 0);
  goTo(walker, [{ x: 1, z: 0 }]);
  for (let i = 0; i < 40; i++) {
    walk(walker, [], 0.5);
    assert.ok(walker.x <= 1.0001 && walker.x >= 0, String(walker.x));
  }
  assert.equal(walker.x, 1);
});
