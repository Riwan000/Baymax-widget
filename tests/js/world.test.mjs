import assert from "node:assert/strict";
import test from "node:test";

import {
  DOCK_Z, DOOR, MAX_WORKERS, SPOT_X, SPOT_Z, assignSpots, createWalker, goTo,
  homeOf, isAt, isWalking, walk,
} from "../../companion/dashboard/static/world/crew.js";
import {
  COLUMN_GAP, ROW_GAP, placeLabels, slotPlace, worldRadius,
} from "../../companion/dashboard/static/world/layout.js";
import {
  byLabelPriority, cloudsMove, diffWorld, frameRate, summarize,
} from "../../companion/dashboard/static/world/state.js";

const project = (id, over = {}) => ({
  id, name: id, type: "default", slot: 0, state: "offline", lastUsedAt: 0, sessions: [],
  stage: { id: 7, progress: 0.5, source: "default" }, ...over,
});

test("no plot overlaps another, and no building hides the workers behind it", () => {
  // What building.js puts on a plot, seen from its own front.
  const PLOT = { side: 4, back: 2.6, front: 5.4 };
  const TALLEST = 4.7;
  const WORKER = 2;
  const CAMERA_POLAR = 0.78;
  const places = Array.from({ length: 200 }, (_, slot) => slotPlace(slot));
  for (const a of places) {
    for (const b of places) {
      if (a === b) continue;
      const right = Math.abs(a.column - b.column) * COLUMN_GAP;
      const ahead = (b.row - a.row) * ROW_GAP;
      if (right >= PLOT.side * 2) continue;
      if (ahead < 0) continue;
      assert.ok(ahead >= PLOT.front + PLOT.back, "yards and buildings overlap");
      const shadow = (TALLEST - WORKER) * Math.tan(CAMERA_POLAR);
      assert.ok(ahead - 1.5 - shadow >= SPOT_Z, "a worker's face is hidden");
    }
  }
});

test("slots fill from the middle and never move", () => {
  const before = Array.from({ length: 12 }, (_, slot) => slotPlace(slot));
  slotPlace(900);
  assert.deepEqual(Array.from({ length: 12 }, (_, slot) => slotPlace(slot)), before);
  const reach = slot => Math.hypot(slotPlace(slot).x, slotPlace(slot).z);
  for (let slot = 1; slot < 200; slot++) assert.ok(reach(slot) >= reach(slot - 1) - 1e-9);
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
  assert.equal(shown.get("blocked").y, 0);
  assert.ok(shown.has("quiet"));
  assert.ok(placeLabels(Array.from({ length: 30 }, (_, i) => box(i))).size < 30);
});

test("labels keep off the workers unless there is nowhere else", () => {
  const label = { id: "a", x: 0, y: 0, width: 50, height: 20 };
  assert.notEqual(placeLabels([label], [{ x: 0, y: 5, width: 10, height: 10, weight: 1 }]).get("a").y, 0);
  assert.equal(placeLabels([label], [{ x: 0, y: 0, width: 900, height: 900, weight: 1 }]).get("a").y, 0);
  const first = placeLabels([label], [{ x: 0, y: 0, width: 4, height: 4, weight: 1 }]);
  const justClear = [{ x: 0, y: 14, width: 4, height: 6, weight: 1 }];
  assert.deepEqual(placeLabels([label], justClear, first).get("a").move, first.get("a").move, "no flicker at the edge");
  assert.equal(placeLabels([label], [], first).get("a").y, 0, "goes back once there is room");
  const crowd = [
    { x: 0, y: -60, width: 900, height: 118, weight: 10 }, { x: 0, y: 60, width: 900, height: 118, weight: 1 },
  ];
  assert.ok(placeLabels([label], crowd).get("a").y > 0, "covers the ordinary worker, not the blocked one");
});

test("drawing slows down unfocused and stops when hidden", () => {
  assert.equal(frameRate({ hidden: true, focused: true, busy: true }), null);
  assert.equal(frameRate({ hidden: false, focused: true, busy: true }), 15);
  assert.equal(frameRate({ hidden: false, focused: true, busy: false, turning: true }), 60);
  assert.equal(frameRate({ hidden: false, focused: false, busy: true }), 5);
  assert.equal(frameRate({ hidden: false, focused: false, busy: true, turning: true }), 5);
  assert.equal(frameRate({ hidden: false, focused: true, busy: false }), 0);
  // Fireworks jerk below 30, but nobody sees them in a hidden window.
  assert.equal(frameRate({ hidden: false, focused: true, busy: true, party: true }), 30);
  assert.equal(frameRate({ hidden: false, focused: true, busy: true, turning: true, party: true }), 60);
  assert.equal(frameRate({ hidden: false, focused: false, busy: true, party: true }), 15);
  assert.equal(frameRate({ hidden: true, focused: false, busy: true, party: true }), null);
});

test("clouds stop when nobody is there, so an unattended world stops drawing", () => {
  const here = { focused: true, sinceInput: 1, calm: false, eco: false };
  assert.equal(cloudsMove(here), true);
  for (const change of [{ focused: false }, { sinceInput: 11 }, { calm: true }, { eco: true }]) {
    assert.equal(cloudsMove({ ...here, ...change }), false, JSON.stringify(change));
  }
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

test("every route is walked to its end without touching a dock or a worker", () => {
  const places = SPOT_X.keys().flatMap(spot => [
    homeOf(spot, { resting: true }), homeOf(spot, { resting: false }),
  ]).toArray();
  for (const from of [DOOR, ...places]) {
    for (const to of [DOOR, ...places]) {
      const walker = createWalker(from.x, from.z);
      goTo(walker, to);
      let seconds = 0;
      while (isWalking(walker) && seconds < 20) {
        walk(walker, 1 / 30);
        seconds += 1 / 30;
        for (const place of places) {
          if (Math.abs(place.x - from.x) < 0.1 || Math.abs(place.x - to.x) < 0.1) continue;
          assert.ok(Math.hypot(place.x - walker.x, place.z - walker.z) > 0.7, "walks into someone");
        }
      }
      assert.ok(seconds < 5, `took ${seconds}s`);
      assert.ok(isAt(walker, to));
    }
  }
});

test("a change of mind halfway still goes round the docks", () => {
  const walker = createWalker(DOOR.x, DOOR.z);
  goTo(walker, homeOf(3, { resting: false }));
  for (let i = 0; i < 20; i++) walk(walker, 1 / 30);
  goTo(walker, homeOf(3, { resting: true }));
  while (isWalking(walker)) {
    walk(walker, 1 / 30);
    assert.ok(walker.z > DOCK_Z + 0.6 || Math.abs(walker.x) < 0.3 || walker.x > SPOT_X[3] - 0.3, JSON.stringify(walker));
  }
});

test("a long frame cannot throw a walker past its target", () => {
  const walker = createWalker(0, 0);
  walker.path = [{ x: 1, z: 0 }];
  for (let i = 0; i < 40; i++) {
    walk(walker, 0.5);
    assert.ok(walker.x <= 1.0001 && walker.x >= 0, String(walker.x));
  }
  assert.equal(walker.x, 1);
});
