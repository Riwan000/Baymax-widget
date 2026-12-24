// The alarm and the celebration with real Three.js objects, but no window.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const context = new Proxy({}, {
  get: (target, key) => (key in target ? target[key] : () => ({ addColorStop() {} })),
  set: (target, key, value) => { target[key] = value; return true; },
});
globalThis.document = { createElement: () => ({ getContext: () => context, style: {} }) };
const WORLD = "../../companion/dashboard/static/world/";
const file = name => readFileSync(new URL(WORLD + name, import.meta.url));
let served = true;
globalThis.fetch = async url => {
  if (!served) return { ok: false, status: 404 };
  const bytes = file(url.replace("/world/", ""));
  return { ok: true, arrayBuffer: async () => bytes.buffer.slice(bytes.byteOffset, bytes.byteOffset + bytes.length) };
};
console.warn = () => {};

const THREE = await import(`${WORLD}three.module.js`);
const { BLINKS_PER_SECOND, blink, createAlarms } = await import(`${WORLD}alarm.js`);
const { PARTY_SECONDS, createParty } = await import(`${WORLD}party.js`);
const { createWorkers } = await import(`${WORLD}workers.js`);
const { SPOT_X } = await import(`${WORLD}crew.js`);
const { loadKit } = await import(`${WORLD}kit.js`);

const place = (x = 0) => ({ light: { x, y: 4, z: 0 }, ground: { x, z: 0 } });
const party = (id = "a", over = {}) => ({ project: { id }, place: new THREE.Vector3(5, 0, 5), height: 4, calm: false, ...over });

test("the alarm blinks clearly, slowly enough to be safe, and stays lit when motion is unwanted", () => {
  // More than three flashes a second can set off a seizure.
  assert.ok(BLINKS_PER_SECOND <= 3);
  // Also at the 5 frames a second of a window in the background.
  for (const fps of [5, 15]) {
    const seen = Array.from({ length: fps * 4 }, (_, i) => blink(i / fps, false));
    assert.ok(Math.max(...seen) > 0.9 && Math.min(...seen) < 0.2, `${fps} fps`);
  }
  assert.equal(new Set([0, 0.3, 0.7].map(t => blink(t, true))).size, 1);
});

test("an alarm shows at once, even before or without its shape, and goes with the request", async () => {
  const scene = new THREE.Scene();
  let arrived = 0;
  served = false;
  const alarms = createAlarms(scene, () => { arrived += 1; });
  alarms.sync(new Map([["a", place()], ["b", place(9)]]));
  assert.equal(scene.children.length, 2);
  await loadKit("alarm");
  assert.equal(arrived, 0);
  served = true;
  alarms.sync(new Map([["a", place()]]));
  assert.equal(scene.children.length, 1);
  await loadKit("alarm");
  assert.equal(arrived, 1);
  const plain = scene.children[0];
  alarms.sync(new Map([["a", place()]]));
  assert.notEqual(scene.children[0], plain, "the real one takes the plain one's place");
  const [real] = scene.children;
  alarms.sync(new Map([["a", place()]]));
  assert.equal(scene.children[0], real, "and is not rebuilt on every poll");
  alarms.sync(new Map());
  assert.equal(scene.children.length, 0);
});

test("a celebration ends by itself and leaves nothing behind", async () => {
  const scene = new THREE.Scene();
  const show = createParty(scene, () => {});
  await show.celebrate(party());
  let freed = 0;
  assert.equal(show.animate(0.01), true);
  assert.deepEqual([...show.guests()], ["a"]);
  const own = scene.children.filter(child => child.material);
  assert.equal(own.length, 4);
  scene.traverse(node => { if (node.isInstancedMesh) node.addEventListener("dispose", () => { freed += 1; }); });
  for (const { geometry, material } of own) for (const part of [geometry, material]) part.addEventListener("dispose", () => { freed += 1; });
  for (let t = 0; t < PARTY_SECONDS + 0.5; t += 0.1) show.animate(0.1);
  assert.deepEqual([scene.children.length, show.isOn(), show.guests().size, freed], [0, false, 0, 9]);
});

test("many at once take turns, and one project has one party", async () => {
  const scene = new THREE.Scene();
  const begun = [];
  const show = createParty(scene, () => {}, ({ id }) => begun.push(id));
  for (const id of ["a", "b", "c", "d", "e", "e"]) await show.celebrate(party(id));
  show.animate(0.01);
  assert.equal(show.guests().size, 3);
  assert.deepEqual(begun, ["a", "b", "c"], "a message comes with its own party");
  const all = new Set();
  let seconds = 0;
  while (show.animate(0.1) && seconds < 60) {
    seconds += 0.1;
    for (const id of show.guests()) all.add(id);
  }
  assert.deepEqual([...all].sort(), ["a", "b", "c", "d", "e"]);
  assert.deepEqual(begun, ["a", "b", "c", "d", "e"]);
  assert.ok(seconds < PARTY_SECONDS * 2 + 1);
});

test("without motion there is a trophy and nothing that flies", async () => {
  const scene = new THREE.Scene();
  const show = createParty(scene, () => {});
  await show.celebrate(party("a", { calm: true }));
  show.animate(0.01);
  assert.equal(scene.children.length, 1);
  const before = JSON.stringify(scene.children[0].children[0].matrix);
  show.animate(1);
  assert.equal(JSON.stringify(scene.children[0].children[0].matrix), before);
});

test("robots dance in hats, but not one that waits for the user or no longer answers", async () => {
  await loadKit("party");
  const scene = new THREE.Scene();
  const workers = createWorkers(scene);
  const states = ["running", "permission", "idle", "stale"];
  const sessions = states.map((state, i) => ({ id: `s${i}`, state, startedAt: i, host: "claude" }));
  workers.sync([{ id: "a", slot: 0, sessions }], { arrived: true });
  const hatted = () => {
    const found = [];
    scene.traverse(node => { if (node.geometry?.index && node.visible && node.material === hatMaterial && node.scale.x === 0.5) found.push(node); });
    return found.length;
  };
  const { solidMaterial: hatMaterial } = await import(`${WORLD}parts.js`);
  workers.animate(0.03, false);
  assert.equal(hatted(), 0);
  workers.dance(new Set(["a"]));
  workers.animate(0.03, false);
  assert.equal(hatted(), 2);
  workers.dance(new Set());
  workers.animate(0.03, false);
  assert.equal(hatted(), 0);
  assert.equal(workers.whereIs("nobody"), null);
  assert.ok(workers.whereIs("s0") instanceof THREE.Vector3);
  assert.equal(SPOT_X.length, 4);
});

test("the World rings an alarm for whoever waits, on a building or on the plaza, and celebrates on request", async () => {
  const { createScene } = await import(`${WORLD}scene.js`);
  const begun = [];
  const world = createScene({ shadowMap: {} }, () => {}, project => begun.push(project.id));
  const make = (id, slot, state) => ({
    id, name: id, type: "default", slot, state, lastUsedAt: 0, tokens: { lifetime: 0, today: 0 },
    stage: slot === null ? null : { id: 8, progress: 1, source: "harness" },
    sessions: [{ id: `${id}-s`, state, startedAt: 0, host: "claude" }],
  });
  const show = (...projects) => {
    world.apply({ projects });
    world.animate(1, 0.05, false, 40);
    return world.alarms.count();
  };
  assert.equal(show(make("a", 0, "running"), make("b", 1, "permission")), 1);
  assert.equal(show(make("a", 0, "permission"), make("b", 1, "permission"), make("unsorted", null, "permission")), 3);
  assert.equal(show(make("a", 0, "running"), make("b", 1, "running")), 0);
  await world.celebrate(make("a", 0, "running"), false);
  world.animate(1, 0.05, false, 40);
  assert.deepEqual([begun, world.isPartying()], [["a"], true]);
  // The building goes in the middle of it.
  show(make("b", 1, "running"));
  for (let t = 0; t < PARTY_SECONDS; t += 0.2) world.animate(t, 0.2, false, 40);
  assert.equal(world.isPartying(), false);
});

test("a project that gets two stages further has one party after another", async () => {
  const begun = [];
  const show = createParty(new THREE.Scene(), () => {}, () => begun.push(1));
  await show.celebrate(party("a"));
  show.animate(0.01);
  await show.celebrate(party("a"));
  show.animate(0.01);
  assert.equal(begun.length, 1);
  for (let t = 0; t < PARTY_SECONDS + 1; t += 0.2) show.animate(0.2);
  assert.equal(begun.length, 2);
});

test("a still party asks for no drawing, and ends by itself", async t => {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const scene = new THREE.Scene();
  let woken = 0;
  const show = createParty(scene, () => { woken += 1; });
  await show.celebrate(party("a", { calm: true }));
  show.animate(0.05);
  assert.deepEqual([show.animate(0.05), show.isOn(), show.guests().size], [false, false, 1]);
  const before = woken;
  t.mock.timers.tick(PARTY_SECONDS * 1000);
  assert.equal(woken, before + 1);
  assert.equal(show.animate(0.05), false);
  assert.deepEqual([show.guests().size, scene.children.length], [0, 0]);
});
