// The buildings made in Blender: that they fit their plot, share their shapes,
// and never leave a project without a building.
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { test } from "node:test";

const context = new Proxy({}, { get: () => () => ({ addColorStop() {} }), set: () => true });
globalThis.document = { createElement: () => ({ getContext: () => context }) };

const WORLD = "../../companion/dashboard/static/world/";
const THREE = await import(`${WORLD}three.module.js`);
const { createBuilding } = await import(`${WORLD}building.js`);
const { TYPES } = await import(`${WORLD}building-types.js`);
const { SPOT_X } = await import(`${WORLD}crew.js`);
const { ROOM_PATTERNS, stack, useKit } = await import(`${WORLD}kit.js`);
const { parseGlb } = await import(`${WORLD}models.js`);
const { CRATE } = await import(`${WORLD}pile.js`);

const read = name => {
  const file = readFileSync(new URL(`${WORLD}${name}.glb`, import.meta.url));
  return parseGlb(file.buffer.slice(file.byteOffset, file.byteOffset + file.byteLength));
};
const KINDS = Object.keys(TYPES);
const shapes = read("startup");
const DOCK = { back: 1.88, halfWidth: 0.65, height: 2 };
const HEIGHT = 4.7;

const build = (stage, id = "a", progress = 0.5, type = "startup") => createBuilding(
  { id, name: "x", type, stage: { id: stage, progress, source: "harness" } }, { x: 0, z: 0 });
const shared = building => {
  const found = [];
  building.group.traverse(({ geometry }) => { if (geometry?.userData.shared) found.push(geometry); });
  return found;
};

// The plain ones have walls whose windows are a picture.
const hasPlainWalls = building => building.group.children.some(({ material }) => material.map && material.emissiveMap && !material.vertexColors);

test("until the shapes are here, the plain tower stands", () => {
  assert.equal(shared(build(9)).length, 0);
  assert.ok(hasPlainWalls(build(7)));
});

test("an incomplete file is refused, and the plain tower stays", () => {
  const damaged = new Map(shapes);
  damaged.delete("crown-glass");
  assert.throws(() => useKit("startup", damaged), /crown/);
  const colourless = read("startup");
  colourless.get("base").deleteAttribute("color");
  assert.throws(() => useKit("startup", colourless), /base/);
  assert.equal(shared(build(9)).length, 0);
  assert.ok(hasPlainWalls(build(7)));
});

test("the tower keeps out of the docks and is as tall as its plot allows", () => {
  useKit("startup", shapes);
  for (const stage of [7, 8, 9]) {
    const [solid] = shared(build(stage));
    const { position } = solid.attributes;
    let roof = 0;
    for (let i = 0; i < position.count; i++) {
      const [x, y, z] = [position.getX(i), position.getY(i), position.getZ(i)];
      const atDock = SPOT_X.some(spot => Math.abs(x - spot) < DOCK.halfWidth);
      assert.ok(!(atDock && y < DOCK.height && z > DOCK.back), `stage ${stage}: ${x}, ${y}, ${z}`);
      // The mast is thin enough to see past; the building is not.
      if (Math.abs(x) > 1) roof = Math.max(roof, y);
      assert.ok(y > -0.001);
    }
    if (stage > 7) assert.ok(roof > HEIGHT - 0.1 && roof < HEIGHT + 0.2, `${roof} tall`);
  }
});

test("more progress means more floors", () => {
  useKit("startup", shapes);
  const heights = [0.1, 0.5, 0.9].map(progress => {
    const [solid] = shared(build(7, "a", progress));
    solid.computeBoundingBox();
    return solid.boundingBox.max.y;
  });
  assert.ok(heights[0] < heights[1] && heights[1] < heights[2], heights.join());
});

test("a hundred towers use the shapes of one, and tearing one down leaves them", () => {
  useKit("startup", shapes);
  const all = Array.from({ length: 100 }, (_, i) => build(9, `project-${i}`));
  const used = new Set(all.flatMap(shared));
  assert.ok(used.size <= 2 + ROOM_PATTERNS, `${used.size} shapes`);
  let freed = false;
  for (const geometry of used) geometry.addEventListener("dispose", () => { freed = true; });
  all[0].dispose();
  assert.equal(freed, false);
});

test("whole rooms are lit, some and not all, and the same ones after a restart", () => {
  useKit("startup", shapes);
  const storeys = [["base", 0], ["floor-0", 1.4], ["crown", 2.5]];
  for (let pattern = 0; pattern < ROOM_PATTERNS; pattern++) {
    const { lamp, room } = stack("startup", storeys, pattern).glass.attributes;
    const lit = Array.from({ length: lamp.count }, (_, i) => lamp.getX(i) > 0);
    const share = lit.filter(Boolean).length / lit.length;
    assert.ok(share > 0.3 && share < 0.9, `${share} lit`);
    for (let i = 0; i < room.count; i++) {
      assert.ok([room.getX(i), room.getY(i)].every(v => v >= -1e-6 && v <= 1 + 1e-6) && room.getZ(i) > 0.2 && room.getZ(i) < 1.5);
    }
    const before = [...lamp.array];
    useKit("startup", shapes);
    assert.deepEqual([...stack("startup", storeys, pattern).glass.attributes.lamp.array], before);
  }
});

test("every type fits its plot at every stage with walls, and frees what is its own", () => {
  for (const type of KINDS) {
    useKit(type, read(type));
    for (const stage of [7, 8, 9]) {
      const building = build(stage, "a", 0.5, type);
      const real = shared(building);
      assert.ok(real.length >= 2, `${type} ${stage}`);
      const all = [];
      building.group.traverse(({ geometry }) => { if (geometry) all.push(geometry); });
      const freed = new Set();
      for (const geometry of all) geometry.addEventListener("dispose", () => freed.add(geometry));
      for (const { attributes: { position } } of real) {
        for (let i = 0; i < position.count; i++) {
          const [x, y, z] = [position.getX(i), position.getY(i), position.getZ(i)];
          const atDock = SPOT_X.some(spot => Math.abs(x - spot) < DOCK.halfWidth);
          assert.ok(!(atDock && y < DOCK.height && z > DOCK.back), `${type} ${stage}: ${x}, ${y}, ${z}`);
          assert.ok(y > -0.001 && Number.isFinite(x + y + z));
          // The pile of crates begins here.
          assert.ok(!(y < 1.4 && x > 2.2 && z < 1.6), `${type} ${stage} stands in the crates: ${x}, ${y}, ${z}`);
        }
      }
      building.dispose();
      for (const geometry of all) assert.equal(freed.has(geometry), !geometry.userData.shared, `${type} ${stage}`);
    }
  }
});

test("what is added to a plot by hand keeps out of the docks too", () => {
  for (const type of KINDS) {
    useKit(type, read(type));
    for (const stage of [7, 8, 9]) {
      const { group } = build(stage, "a", 0.5, type);
      group.position.set(0, 0, 0);
      group.rotation.set(0, 0, 0);
      group.updateMatrixWorld(true);
      group.traverse(mesh => {
        if (!mesh.geometry || mesh.geometry.userData.shared) return;
        const { position } = mesh.geometry.attributes;
        const at = mesh.position.clone();
        for (let i = 0; i < position.count; i++) {
          const { x, y, z } = at.fromBufferAttribute(position, i).applyMatrix4(mesh.matrixWorld);
          const atDock = SPOT_X.some(spot => Math.abs(x - spot) < DOCK.halfWidth);
          assert.ok(!(atDock && y < DOCK.height && z > DOCK.back), `${type} ${stage}: ${x}, ${y}, ${z}`);
        }
      });
    }
  }
});

test("only a finished building has its roof", () => {
  const roofs = { default: "roof", startup: "crown", client: "roof", side: "roof", research: "dome", portfolio: "roof" };
  const open = { side: "rafters", research: "ribs", portfolio: "deck" };
  for (const type of KINDS) {
    const kit = read(type);
    useKit(type, kit);
    // A colour nothing else has shows whether a shape was used.
    const mark = (name, red) => kit.get(name).setAttribute("color", new THREE.Float32BufferAttribute(
      Array.from({ length: kit.get(name).attributes.position.count * 3 }, () => red), 3));
    mark(roofs[type], 7);
    if (open[type]) mark(open[type], 9);
    const has = (stage, red) => shared(build(stage, "a", 0.5, type)).some(({ attributes: { color } }) => color.array.includes(red));
    assert.deepEqual([has(7, 7), has(8, 7), has(9, 7)], [false, true, true], type);
    if (open[type]) assert.deepEqual([has(7, 9), has(8, 9)], [true, false], type);
  }
});

test("two bays make one room", () => {
  useKit("startup", read("startup"));
  const { room } = stack("startup", [["floor-0", 0]], 0).glass.attributes;
  // The left bay of a room of two ends where the right one starts, at its middle.
  const middle = Array.from({ length: room.count }, (_, i) => i).filter(i => Math.abs(room.getX(i) - 0.5) < 0.02);
  assert.ok(middle.length >= 16, `${middle.length} corners`);
});

test("each file is refused when a shape it needs is missing", () => {
  for (const type of [...KINDS, "props"]) {
    const damaged = read(type);
    const needed = ["roof", "dome", "crown", "tree"].find(name => damaged.has(name));
    damaged.delete(needed);
    assert.throws(() => useKit(type, damaged), new RegExp(needed), type);
  }
});

test("a finished building has the tree from Blender, and its crate is the size the pile counts on", () => {
  const before = build(9).group.children.at(-1).geometry.attributes.position.count;
  const props = read("props");
  useKit("props", props);
  const after = build(9).group.children.at(-1).geometry.attributes.position.count;
  assert.ok(after > before);
  // Up close there are leaves, which belong to this building alone.
  let leaves = 0;
  build(9).group.traverse(({ parent, geometry }) => { if (parent?.isLOD && geometry && !geometry.userData.shared) leaves++; });
  assert.equal(leaves, 1);
  props.get("crate").computeBoundingBox();
  const { min, max } = props.get("crate").boundingBox;
  for (const axis of ["x", "y", "z"]) if (axis !== "y") assert.ok(Math.abs(max[axis] - min[axis] - CRATE) < 1e-3);
  assert.ok(Math.abs(max.y - CRATE / 2) < 1e-3);
});
