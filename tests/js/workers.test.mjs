// The workers with real Three.js objects, but no window: only the 2D canvas
// their faces are drawn on has to be faked.
import assert from "node:assert/strict";
import { test } from "node:test";

const context = new Proxy({}, {
  get: (target, key) => (key in target ? target[key] : () => ({ addColorStop() {} })),
  set: (target, key, value) => { target[key] = value; return true; },
});
globalThis.document = { createElement: () => ({ getContext: () => context, style: {} }) };

const WORLD = "../../companion/dashboard/static/world/";
const THREE = await import(`${WORLD}three.module.js`);
const { createWorkers } = await import(`${WORLD}workers.js`);
const { DOCK_Z, DOOR, SPOT_X } = await import(`${WORLD}crew.js`);

const FRAME = 1 / 30;
const session = (id, state = "running") => ({ id, state, startedAt: Number(id.slice(1)), host: "claude" });
const project = (...sessions) => ({ id: "a", slot: 0, sessions });

function world() {
  const scene = new THREE.Scene();
  const workers = createWorkers(scene);
  const bots = () => scene.children
    .filter(plot => plot.type === "Group")
    .flatMap(plot => plot.children.filter(child => child.type === "Group"));
  const run = (seconds, each = () => {}) => {
    for (let t = 0; t < seconds; t += FRAME) {
      workers.animate(FRAME, false);
      each(bots());
    }
  };
  return { workers, bots, run };
}

function assertApart(bots) {
  // Those still inside the door are not on show yet.
  const out = bots.map(bot => bot.position).filter(p => Math.hypot(p.x - DOOR.x, p.z - DOOR.z) > 0.3);
  for (const [i, a] of out.entries()) {
    for (const b of out.slice(i + 1)) {
      assert.ok(Math.hypot(a.x - b.x, a.z - b.z) > 0.7, "two workers walk through each other");
    }
  }
}

test("sessions starting and ending together never walk through each other", () => {
  const { workers, bots, run } = world();
  workers.sync([project()], { arrived: true });
  workers.sync([project(...["s1", "s2", "s3", "s4"].map(id => session(id)))], { arrived: false });
  run(15, assertApart);
  assert.equal(bots().length, 4);
  // One leaves while its replacement comes in for the same spot.
  workers.sync([project(...["s2", "s3", "s4", "s5"].map(id => session(id, "idle")))], { arrived: false });
  run(20, assertApart);
  assert.equal(bots().length, 4);
  assert.ok(bots().every(bot => SPOT_X.includes(bot.position.x) && bot.position.z === DOCK_Z));
});

test("a session waiting for approval is not kept behind the queue", () => {
  const { workers, bots, run } = world();
  workers.sync([project(...["s1", "s2", "s3", "s4"].map(id => session(id)))], { arrived: true });
  run(1);
  const before = new Set(bots());
  const next = [session("s5"), session("s6"), session("s7"), session("s8", "permission")];
  workers.sync([project(...next)], { arrived: false });
  let shownAfter = null;
  let seconds = 0;
  // The only one labels must keep off at all costs, so the weight tells it apart.
  const { low } = workers.heads().find(head => head.weight > 1);
  const isBlocked = bot => !before.has(bot) && bot.getWorldPosition(new THREE.Vector3()).setY(low.y).distanceTo(low) < 0.1;
  run(30, all => {
    seconds += FRAME;
    assertApart(all);
    if (shownAfter === null && all.some(isBlocked)) shownAfter = seconds;
  });
  assert.ok(shownAfter < 5, `came out after ${shownAfter}s`);
  assert.equal(bots().length, 4);
});

test("any order of starts, ends and returns settles without two in one place", () => {
  let seed = 7;
  const random = n => (seed = (seed * 16807) % 2147483647) % n;
  const states = ["running", "idle", "permission", "thinking"];
  for (let round = 0; round < 60; round++) {
    const { workers, bots, run } = world();
    let live = [];
    for (let step = 0; step < 6; step++) {
      live = ["s1", "s2", "s3", "s4", "s5", "s6"].filter(() => random(2)).map(id => session(id, states[random(4)]));
      workers.sync([project(...live)], { arrived: false });
      run(0.5 + random(20) / 10, assertApart);
    }
    run(25, assertApart);
    assert.equal(bots().length, Math.min(4, live.length));
    assert.ok(bots().every(bot => SPOT_X.includes(bot.position.x)), "someone never arrived");
  }
});

test("the last worker of a project that disappears walks off instead of vanishing", () => {
  const { workers, bots, run } = world();
  workers.sync([project(session("s1", "permission"))], { arrived: true });
  run(1);
  workers.sync([], { arrived: false });
  run(0.2);
  assert.equal(workers.count(), 0);
  assert.equal(bots().length, 1);
  assert.equal(workers.heads().length, 0, "labels no longer dodge it");
  run(5);
  assert.equal(bots().length, 0);
});

test("a session that comes back turns round where it is", () => {
  const { workers, bots, run } = world();
  workers.sync([project(session("s1"))], { arrived: true });
  run(1);
  workers.sync([project()], { arrived: false });
  run(0.6);
  const before = bots()[0].position.clone();
  workers.sync([project(session("s1"))], { arrived: false });
  run(FRAME);
  assert.equal(bots().length, 1);
  assert.ok(bots()[0].position.distanceTo(before) < 0.3);
});
