// The robots' shape from Blender, their colours, their screens and their poses.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const WORLD = "../../companion/dashboard/static/world/";
const context = new Proxy({}, { get: () => () => ({ addColorStop() {} }), set: () => true });
globalThis.document = { createElement: () => ({ getContext: () => context, style: {} }) };
const THREE = await import(`${WORLD}three.module.js`);
const { createBot, poseFor } = await import(`${WORLD}bot.js`);
const { SPOT_X } = await import(`${WORLD}crew.js`);
const { COLUMNS, FACES, ROWS, pixelsOf } = await import(`${WORLD}faces.js`);
const { parseGlb } = await import(`${WORLD}models.js`);
const { HOSTS, STATE } = await import(`${WORLD}palette.js`);
const { JOINT, U, paintShell, shellFor, useShapes } = await import(`${WORLD}rafiq.js`);

const file = readFileSync(new URL(`${WORLD}rafiq.glb`, import.meta.url));
const bytes = file.buffer.slice(file.byteOffset, file.byteOffset + file.byteLength);
const shapes = parseGlb(bytes);
const JOINTS = ["head", "body", "arm", "fore", "leg"];
const TWICE = new Set(["arm", "fore", "leg"]);
const STILL = { walking: false, docked: false };

test("he has every joint, and stays light enough for a crowd", () => {
  assert.deepEqual([...shapes.keys()].sort(), [...JOINTS.flatMap(j => [`${j}-fixed`, `${j}-shell`]), "screen"].sort());
  let triangles = 0;
  for (const [name, { index }] of shapes) triangles += (index.count / 3) * (TWICE.has(name.split("-")[0]) ? 2 : 1);
  assert.ok(triangles <= 6000, `${triangles} triangles`);
});

test("he stands on the ground and fits in his dock", () => {
  const { leg, head } = paintShell(shapes, "claude", false);
  leg.computeBoundingBox();
  head.computeBoundingBox();
  assert.ok(Math.abs(leg.boundingBox.min.y + JOINT.leg[1] * U) < 0.01, "floats or sinks");
  const { size, squash } = poseFor("idle", 0, { walking: false, docked: true });
  const width = ((head.boundingBox.max.x - head.boundingBox.min.x) * size) / Math.sqrt(squash);
  assert.ok(width < 1.19, "ears through the sides of the dock");
});

// Every corner of a robot, at many moments of a state. Props he holds are left out.
function eachPoint(state, visit) {
  useShapes(shapes);
  const bot = createBot("claude");
  const point = new THREE.Vector3();
  for (let t = 0; t < 12; t += 0.13) {
    for (let settle = 0; settle < 4; settle++) bot.update(state, t, 1, { walking: false, docked: false, calm: false });
    bot.group.updateMatrixWorld(true);
    const parts = new Set(["head", "body", "arm", "fore", "leg"].map(joint => shellFor("claude", state === "stale")[joint]));
    bot.group.traverse(node => {
      if (!parts.has(node.geometry)) return;
      const corners = node.geometry.attributes.position;
      for (let i = 0; i < corners.count; i += 3) visit(point.fromBufferAttribute(corners, i).applyMatrix4(node.matrixWorld));
    });
  }
}

test("whatever two neighbours are doing, they stay on their own side", () => {
  const columns = [...SPOT_X].sort((a, b) => a - b);
  const half = Math.min(...columns.slice(1).map((x, i) => x - columns[i])) / 2;
  for (const state of ["permission", "editing", "running", "thinking", "done", "stale"]) {
    let reach = 0;
    eachPoint(state, point => { reach = Math.max(reach, Math.abs(point.x)); });
    assert.ok(reach < half, `${state} reaches ${reach.toFixed(3)} of ${half}`);
  }
});

test("his hands stay out of the bench he works at", () => {
  for (const state of ["running", "editing"]) {
    eachPoint(state, point => {
      const inBench = point.y > 0.45 && point.y < 0.55 && point.z > 0.475 && point.z < 1.025;
      assert.ok(!inBench, `${state}: ${point.toArray().map(v => v.toFixed(2))}`);
    });
  }
});

test("a damaged file is refused, and the robots on show stay whole", () => {
  assert.throws(() => parseGlb(bytes.slice(0, 60_000)), /cut short/);
  useShapes(shapes);
  const before = shellFor("claude", false);
  for (const name of ["head-shell", "screen"]) {
    const damaged = new Map(shapes);
    damaged.delete(name);
    assert.throws(() => useShapes(damaged), new RegExp(name));
  }
  assert.equal(shellFor("claude", false), before);
});

test("robots already on show change over when his shape arrives", () => {
  const bot = createBot("claude");
  const still = { walking: false, docked: true, calm: true };
  bot.update("idle", 0, 0.1, still);
  const gone = shellFor("claude", false);
  useShapes(new Map(shapes));
  bot.update("idle", 0, 0.1, still);
  const old = new Set(Object.values(gone));
  bot.group.traverse(node => assert.ok(!old.has(node.geometry) && !old.has(node.material)));
});

test("the tool changes his shell and nothing else", () => {
  const paints = Object.keys(HOSTS).map(id => paintShell(shapes, id, false));
  const shellColor = shell => shell.leg.attributes.color.array.slice(0, 3).join();
  assert.equal(new Set(paints.map(shellColor)).size, paints.length);
  const shellVertices = shapes.get("leg-shell").attributes.position.count;
  const metal = shell => shell.leg.attributes.color.array.slice(shellVertices * 3).join();
  assert.equal(new Set(paints.map(metal)).size, 1);
  assert.equal(shellColor(paintShell(shapes, "claude", true)), shellColor(paintShell(shapes, "cursor", true)), "no reply is grey for all");
});

test("every state has a face of its own shape that fits on the screen", () => {
  for (const state of Object.keys(STATE).filter(s => s !== "idle" && s !== "offline")) assert.ok(FACES[state], state);
  const shapesOf = Object.values(FACES).map(([first]) => {
    const pixels = pixelsOf(first);
    assert.ok(pixels.every(([x, y]) => x >= 0 && x < COLUMNS && y >= 0 && y < ROWS));
    return pixels.map(([x, y]) => `${x},${y}`).sort().join(" ");
  });
  assert.equal(new Set(shapesOf).size, shapesOf.length);
});

test("every pose moves only joints he has", () => {
  const known = Object.keys(poseFor("idle", 0, STILL)).sort();
  for (const state of Object.keys(STATE)) {
    for (const how of [STILL, { walking: true, docked: false }, { walking: false, docked: true }]) {
      const pose = poseFor(state, 1.3, how);
      assert.deepEqual(Object.keys(pose).sort(), known, state);
      assert.ok(Object.values(pose).every(Number.isFinite), state);
    }
  }
});
