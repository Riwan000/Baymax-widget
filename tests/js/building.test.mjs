import assert from "node:assert/strict";
import test from "node:test";

// Buildings paint their windows and signs on a canvas, which Node doesn't have.
const context = new Proxy({}, { get: () => () => {}, set: () => true });
globalThis.document = { createElement: () => ({ getContext: () => context }) };

const { createBuilding } = await import("../../companion/dashboard/static/world/building.js");
const { TYPES } = await import("../../companion/dashboard/static/world/building-types.js");
const { FACING } = await import("../../companion/dashboard/static/world/layout.js");
const { SPOT_X } = await import("../../companion/dashboard/static/world/crew.js");
const { Vector3 } = await import("../../companion/dashboard/static/world/three.module.js");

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
