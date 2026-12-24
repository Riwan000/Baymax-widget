import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import test from "node:test";

// Buildings paint their windows and signs on a canvas, which Node doesn't have.
const context = new Proxy({}, { get: () => () => {}, set: () => true });
globalThis.document = { createElement: () => ({ getContext: () => context }) };

const { createBuilding } = await import("../../companion/dashboard/static/world/building.js");
const { TYPES } = await import("../../companion/dashboard/static/world/building-types.js");
const { FACING, ROW_GAP } = await import("../../companion/dashboard/static/world/layout.js");
const { SPOT_X, SPOT_Z } = await import("../../companion/dashboard/static/world/crew.js");
const { STATE } = await import("../../companion/dashboard/static/world/palette.js");
const { DEPTH } = await import("../../companion/dashboard/static/world/site.js");
const { Raycaster, Vector3 } = await import("../../companion/dashboard/static/world/three.module.js");

const DOCK = { back: 1.88, halfWidth: 0.65, height: 2 };
// The site board as siteBoard() places it: its text runs to this edge.
const BOARD = { right: -1.75, front: 1.66, bottom: 1.6 };

function build(type, stage, id = "c:/code/x") {
  return createBuilding(
    { id, name: "x", type, stage: { id: stage, progress: 0.5, source: "harness" } }, { x: 0, z: 0 });
}

// Every corner of the standing building, seen from its own front. What swings
// or waves is left out, and so is the board itself.
function corners(building) {
  const solid = building.group.children.at(-1);
  const { position } = solid.geometry.attributes;
  return Array.from({ length: position.count }, (_, i) => new Vector3().fromBufferAttribute(position, i));
}

const everyBuilding = Object.keys(TYPES).flatMap(type => [1, 2, 3, 4, 5, 6, 7, 8, 9].map(stage => [type, stage]));

test("every type can be built at every stage, and an unknown one is the plain block", () => {
  for (const [type, stage] of everyBuilding) {
    const { bounds, beacon, label, group } = build(type, stage);
    for (const point of [bounds.min, bounds.max, beacon, label]) {
      assert.ok(point.toArray().every(Number.isFinite), `${type} at stage ${stage}`);
    }
    assert.equal(group.rotation.y, FACING);
  }
  assert.equal(corners(build("castle", 9)).length, corners(build("default", 9)).length);
});

test("no building reaches into the docks, where robots rest", () => {
  for (const [type, stage] of everyBuilding) {
    for (const { x, y, z } of corners(build(type, stage))) {
      const atDock = SPOT_X.some(spot => Math.abs(x - spot) < DOCK.halfWidth);
      assert.ok(!(atDock && y < DOCK.height && z > DOCK.back), `${type} at stage ${stage}: ${x}, ${y}, ${z}`);
    }
  }
});

test("no roof covers the text on the site board", () => {
  for (const [type, stage] of everyBuilding.filter(([, stage]) => stage === 7 || stage === 8)) {
    for (const { x, y, z } of corners(build(type, stage))) {
      // The board's own posts are lower and stand behind it.
      const covers = x < BOARD.right && z > BOARD.front && y > BOARD.bottom;
      assert.ok(!covers, `${type} at stage ${stage}: ${x}, ${y}, ${z}`);
    }
  }
});

test("every type leaves some windows dark, so that lit ones mean something", () => {
  for (const [type, { skin }] of Object.entries(TYPES)) {
    assert.match(skin.lit, /^[01]{16}$/, type);
    assert.ok(skin.lit.includes("1") && skin.lit.includes("0"), type);
  }
});

test("tearing a building down frees all of its own meshes", () => {
  for (const type of Object.keys(TYPES)) {
    const building = build(type, 9);
    const left = new Set(building.group.children.map(mesh => mesh.geometry));
    for (const geometry of left) geometry.addEventListener("dispose", () => left.delete(geometry));
    building.dispose();
    assert.equal(left.size, 0, type);
  }
});

test("from the overview a crane never covers a robot of the row behind", () => {
  const ray = new Raycaster();
  const up = new Vector3(0, 1, 0);
  const place = (x, y, z) => new Vector3(x, y, z).applyAxisAngle(up, FACING);
  const robots = SPOT_X.flatMap(spot => [-0.3, 0, 0.3].flatMap(dx => [0.4, 1.2, 2].map(y => place(spot + dx, y, SPOT_Z - ROW_GAP))));
  const polar = 1.03;
  for (const type of Object.keys(TYPES)) {
    for (const id of ["c:/code/a", "c:/code/project-b", "d", "zebra"]) {
      const building = build(type, 7, id);
      const jib = building.group.children.find(mesh => mesh.position.z < -DEPTH / 2 && mesh.position.y > 2);
      let [least, most] = [Infinity, -Infinity];
      for (let step = 0; step < 14; step++) {
        building.move(step, 1, true);
        least = Math.min(least, jib.rotation.y);
        most = Math.max(most, jib.rotation.y);
        building.group.updateMatrixWorld(true);
        for (const distance of [30, 60]) {
          const eye = new Vector3(Math.sin(polar) * Math.sin(FACING), Math.cos(polar), Math.sin(polar) * Math.cos(FACING)).multiplyScalar(distance);
          for (const robot of robots) {
            const way = robot.clone().sub(eye);
            ray.far = way.length();
            ray.set(eye, way.normalize());
            assert.equal(ray.intersectObject(jib).length, 0, `${type} ${id} at ${jib.rotation.y}`);
          }
        }
      }
      assert.ok(most - least > 0.15, "it does move");
      const before = jib.rotation.y;
      building.move(99, 1, false);
      assert.equal(jib.rotation.y, before, "and rests when nobody works");
    }
  }
});

test("every state and every idle name can be read over a white cloud", () => {
  const css = readFileSync(new URL("../../companion/dashboard/static/world/world.css", import.meta.url), "utf8");
  const [, panel] = css.match(/--panel: rgba\(6, 26, 20, ([.\d]+)\)/);
  const [, idle] = css.match(/\.label:not\(\.full\) \{ background: rgba\(6, 26, 20, ([.\d]+)\)/);
  const [, name] = css.match(/\.label \{[^}]*color: (#[0-9a-f]{6})/);
  const parse = hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16) / 255);
  const linear = c => (c <= 0.04045 ? c / 12.92 : ((c + 0.055) / 1.055) ** 2.4);
  const luminance = rgb => rgb.map(linear).reduce((sum, c, i) => sum + c * [0.2126, 0.7152, 0.0722][i], 0);
  const contrast = (hex, alpha) =>
    (luminance(parse(hex)) + 0.05) / (luminance([6, 26, 20].map(c => (c / 255) * alpha + 1 - alpha)) + 0.05);
  const hard = Object.entries(STATE).map(([state, { color }]) => [state, contrast(color, Number(panel))]);
  hard.push(["idle name", contrast(name, Number(idle))]);
  assert.deepEqual(hard.filter(([, value]) => value < 4.5), []);
});
