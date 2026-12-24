// The token crates beside every building, all drawn in one go: a mesh for each
// would be two thousand draw calls in a world of a hundred projects.
import * as THREE from "./three.module.js";
import { FACING, slotPlace } from "./layout.js";
import { Parts, solidMaterial } from "./parts.js";
import { kitShape } from "./kit.js";
import { CRATE, crateCount, crateSpot } from "./pile.js";

const DROP_HEIGHT = 3;
const DROP_STAGGER = 0.7;
const GRAVITY = 12;
const BOUNCE = 0.3;
// Slower than this it stays down, or it would tremble for ever.
const REST_SPEED = 0.7;
const WOOD = 0xb98550;
const STRAP = 0x6d4727;
const SHADES = [1, 0.86, 0.94, 0.8, 0.9];

function crateGeometry() {
  const parts = new Parts();
  // A dark rim and a pale panel on each face. Straps across the middle, as they
  // first were, made one crate look like four, and the crates are there to count.
  const panel = CRATE - 0.12;
  parts.box(STRAP, CRATE - 0.02, CRATE - 0.02, CRATE - 0.02, 0, 0, 0);
  parts.box(WOOD, CRATE, panel, panel, 0, 0, 0);
  parts.box(WOOD, panel, CRATE, panel, 0, 0, 0);
  parts.box(WOOD, panel, panel, CRATE, 0, 0, 0);
  return parts.merge();
}

export function createCrates(scene) {
  let geometry = crateGeometry();
  // project id -> { count, slot, start, falling: Map(crate -> { height, speed }) }
  let piles = new Map();
  let mesh = null;
  const matrix = new THREE.Matrix4();
  const color = new THREE.Color();

  function put(pile, index, height) {
    const spot = crateSpot(index);
    const { x, z } = slotPlace(pile.slot);
    // Not quite straight, but the same way every time.
    const turn = FACING + (((index * 7) % 5) - 2) * 0.03;
    matrix.makeRotationY(turn).setPosition(
      x + spot.x * Math.cos(FACING) + spot.z * Math.sin(FACING), spot.y + height,
      z - spot.x * Math.sin(FACING) + spot.z * Math.cos(FACING),
    );
    mesh.setMatrixAt(pile.start + index, matrix);
  }

  function lay() {
    const total = [...piles.values()].reduce((sum, pile) => sum + pile.count, 0);
    if (!mesh || mesh.instanceMatrix.count < total) {
      mesh?.removeFromParent();
      mesh?.dispose();
      mesh = new THREE.InstancedMesh(geometry, solidMaterial, Math.max(64, total * 2));
      mesh.castShadow = mesh.receiveShadow = true;
      mesh.frustumCulled = false;
      scene.add(mesh);
    }
    let start = 0;
    for (const pile of piles.values()) {
      pile.start = start;
      start += pile.count;
      for (let i = 0; i < pile.count; i++) {
        put(pile, i, pile.falling.get(i)?.height ?? 0);
        mesh.setColorAt(pile.start + i, color.setScalar(SHADES[(i * 3 + pile.slot) % SHADES.length]));
      }
    }
    mesh.count = total;
    mesh.instanceMatrix.needsUpdate = true;
    if (mesh.instanceColor) mesh.instanceColor.needsUpdate = true;
  }

  // `projects` is a Map of those with a building. Returns true when the
  // shadows are out of date; for falling crates that is once they have landed. A project seen for the first time has its crates in place: they
  // were earned before the window was opened.
  function sync(projects) {
    let changed = false;
    const next = new Map();
    for (const [id, project] of projects) {
      const count = crateCount(project.tokens.lifetime);
      const before = piles.get(id);
      if (before && before.count === count && before.slot === project.slot) {
        next.set(id, before);
        continue;
      }
      changed = true;
      const falling = new Map([...(before?.falling ?? [])].filter(([i]) => i < count));
      for (let i = before?.count ?? count; i < count; i++) {
        falling.set(i, { height: DROP_HEIGHT + (i - before.count) * DROP_STAGGER, speed: 0 });
      }
      next.set(id, { count, slot: project.slot, start: 0, falling });
    }
    changed ||= next.size !== piles.size;
    piles = next;
    if (changed) lay();
    return changed && ![...piles.values()].some(pile => pile.falling.size);
  }

  // Returns { busy, landed }: `landed` when one came to rest and the shadows
  // have to be drawn again.
  function animate(dt, calm) {
    let busy = false;
    let landed = false;
    for (const pile of piles.values()) {
      for (const [i, crate] of pile.falling) {
        crate.speed -= GRAVITY * dt;
        crate.height += crate.speed * dt;
        if (crate.height <= 0) {
          crate.height = 0;
          crate.speed *= -BOUNCE;
        }
        if (calm || (crate.height === 0 && crate.speed < REST_SPEED)) {
          crate.height = 0;
          pile.falling.delete(i);
          landed = true;
        } else busy = true;
        put(pile, i, crate.height);
        mesh.instanceMatrix.needsUpdate = true;
      }
    }
    return { busy, landed };
  }

  // The ones from Blender have arrived.
  function refresh() {
    geometry.dispose();
    // Its own copy: an instanced mesh frees nothing, but `dispose` above would.
    geometry = kitShape("props", "crate").clone();
    if (mesh) mesh.geometry = geometry;
  }

  return { sync, animate, refresh, count: () => mesh?.count ?? 0 };
}
