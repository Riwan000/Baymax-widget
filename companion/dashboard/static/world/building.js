// Builds one project's plot at its stage, in the style of its type.
//
// Every beam and plank is baked into a single mesh with vertex colours. The
// prototype gave each part its own mesh, about 80 draw calls per building,
// which is fine for 6 projects and hopeless for 100.
import * as THREE from "./three.module.js";
import { TYPES } from "./building-types.js";
import { stack, windowMaterial } from "./kit.js";
import { FACING } from "./layout.js";
import { Parts, canvasTexture, solidMaterial } from "./parts.js";
import { TYPE_ACCENT } from "./palette.js";
import {
  COLOR, DEPTH, FLOOR, PLINTH, WIDTH, addBlueprint, addFrame, addRebar, addScaffold, addStakes,
  addTable, addTrees, craneBase, craneJib, siteBoard,
} from "./site.js";

// The part of the plot in front of the building, where the workers are.
const YARD = { x: 3.9, z: 5.4, height: 2 };
// The crane swings a little over its own building. Any further and, from the
// overview, its arm crosses the robots of the row behind, even a waiting one.
const JIB = { ahead: Math.PI / 2, spread: 0.05, swing: 0.12, speed: 0.5 };
// From further away than this a railing is thinner than a pixel. The slack keeps
// it from flickering in and out right at the edge.
const FINE_REACH = 26;
const FINE_SLACK = 0.08;
// So that the hook swings over a dome or a ridge, not through it.
const HOOK_ROOM = 0.5;
// Neon never goes fully dark: it is how a type is told from the next.
const GLOW = { base: 0.25, gain: 0.7 };

// Stable per-project variety, so a building looks the same after a restart.
function seedOf(text) {
  let hash = 2166136261;
  for (let i = 0; i < text.length; i++) hash = Math.imul(hash ^ text.charCodeAt(i), 16777619);
  return (hash >>> 0) / 4294967296;
}

// One tile is one window: a floor high and a sixth of the front wide. Walls
// repeat it, so a taller building has more windows, not stretched ones.
const TILES = 4;
const TILE_WIDTH = 0.57;
function paintSkin({ wall, on, off, light, at, lit, boards }) {
  const isLit = [...lit].map(tile => tile === "1");
  const [left, top, width, height] = at;
  const paint = (back, bright, dark, seams) => canvasTexture(256, 256, (ctx, w, h) => {
    ctx.fillStyle = back;
    ctx.fillRect(0, 0, w, h);
    const cell = w / TILES;
    if (seams) {
      ctx.fillStyle = seams;
      for (let y = 0; y < h; y += cell / 5) ctx.fillRect(0, y, w, 2);
    }
    isLit.forEach((shines, i) => {
      ctx.fillStyle = shines ? bright : dark;
      ctx.fillRect(((i % TILES) + left) * cell, (Math.floor(i / TILES) + top) * cell, cell * width, cell * height);
    });
  });
  const map = paint(wall, on, off, boards);
  const glow = paint("#000000", light, "#000000");
  for (const texture of [map, glow]) texture.wrapS = texture.wrapT = THREE.RepeatWrapping;
  return { map, glow };
}
// Shared by every building of a type, and so never disposed of.
const skins = new Map();

function wallMaterial(type) {
  if (!skins.has(type)) skins.set(type, paintSkin(type.skin));
  const { map, glow } = skins.get(type);
  return new THREE.MeshStandardMaterial({
    map, emissiveMap: glow, emissive: 0xffffff, emissiveIntensity: 0, roughness: 0.7,
  });
}

function wallGeometry(width, depth, height, floorHeight, seed) {
  const geometry = new THREE.BoxGeometry(width, height, depth);
  const uv = geometry.attributes.uv;
  const offset = Math.floor(seed * TILES) / TILES;
  for (let i = 0; i < uv.count; i++) {
    // Faces 0-1 are the sides, 4-5 front and back; the roof slab hides 2-3.
    const across = i < 8 ? depth : width;
    uv.setXY(i, offset + (uv.getX(i) * across) / (TILE_WIDTH * TILES), offset + (uv.getY(i) * height) / (floorHeight * TILES));
  }
  return geometry;
}

// Casts no shadow: those are not redrawn when it comes and goes.
function upClose(geometry) {
  const details = new THREE.Mesh(geometry, solidMaterial);
  details.receiveShadow = true;
  const near = new THREE.LOD();
  near.addLevel(details, 0);
  near.addLevel(new THREE.Object3D(), FINE_REACH, FINE_SLACK);
  return near;
}

export function createBuilding(project, place) {
  const { id: stage, progress } = project.stage;
  const type = TYPES[project.type] ?? TYPES.default;
  const accent = TYPE_ACCENT[project.type] ?? TYPE_ACCENT.default;
  const seed = seedOf(project.id);
  // Four floors at most: a fifth hid the workers of the building behind.
  const floors = type.floors(seed);
  const top = PLINTH + floors * type.floorHeight;
  const parts = new Parts();
  const glow = new Parts();
  const group = new THREE.Group();
  const owned = new Set();
  const moving = [];
  group.position.set(place.x, 0, place.z);
  group.rotation.y = FACING;

  // Adds a mesh that is freed with the building. solidMaterial is everyone's.
  const add = (mesh, ...resources) => {
    group.add(mesh);
    for (const resource of [mesh.geometry, ...resources]) owned.add(resource);
  };

  if (stage <= 4) addStakes(parts);
  if (stage >= 2 && stage <= 5) {
    if (stage === 5) addRebar(parts);
    else addTable(parts, stage);
  }
  if (stage === 4) addBlueprint(parts);
  if (stage >= 5) parts.box(COLOR.plinth, WIDTH + 0.4, PLINTH, DEPTH + 0.4, 0, PLINTH / 2, 0);

  let facade = null;
  let body = null;
  let glowing = null;
  let builtTo = PLINTH;
  let beacon = null;
  if (stage >= 7) {
    const finished = stage >= 8;
    // Whole floors only: half a window reads as a glitch, not as progress.
    const built = finished || type.low ? floors : Math.min(floors - 1, Math.max(1, Math.round(floors * progress)));
    builtTo = PLINTH + built * type.floorHeight;
    beacon = type.build({
      parts, glow, moving, add, accent, seed, top, builtTo, finished, name: project.name,
      storeys(name, storeys, pattern) {
        const { solid, fine, glass } = stack(name, storeys, pattern);
        facade = windowMaterial();
        owned.add(facade);
        body = new THREE.Mesh(solid, solidMaterial);
        const windows = new THREE.Mesh(glass, facade);
        body.castShadow = body.receiveShadow = windows.castShadow = true;
        group.add(body, windows);
        if (fine) group.add(upClose(fine));
      },
      walls(width, depth, height, from = PLINTH) {
        if (!facade) owned.add(facade = wallMaterial(type));
        const mesh = new THREE.Mesh(wallGeometry(width, depth, height, type.floorHeight, seed), facade);
        mesh.position.y = from + height / 2;
        mesh.castShadow = mesh.receiveShadow = true;
        add(mesh);
      },
    });
    if (!finished && !type.low && !body) parts.box(COLOR.plinth, WIDTH + 0.06, 0.1, DEPTH + 0.06, 0, builtTo + 0.05, 0);
  }
  if (glow.items.length) {
    glowing = new THREE.MeshStandardMaterial({ color: glow.items[0].color, emissive: glow.items[0].color, roughness: 0.6 });
    add(new THREE.Mesh(glow.merge(), glowing), glowing);
  }
  if (stage === 6 || stage === 7) {
    if (builtTo < top) addFrame(parts, builtTo, top);
    const jib = craneJib(craneBase(parts, top + (stage === 7 ? type.rise + (type.low ? HOOK_ROOM : 0) : 0)));
    const middle = JIB.ahead + (seed - 0.5) * JIB.spread;
    let swung = 0;
    jib.rotation.y = middle;
    add(jib);
    moving.push((time, on, dt) => {
      if (!on) return;
      swung += dt * JIB.speed;
      jib.rotation.y = middle + Math.sin(swung) * JIB.swing;
    });
  }
  if (stage === 7 || stage === 8) addScaffold(parts, top, type.scaffoldFrom);
  if (stage === 9) {
    const leaves = new Parts();
    addTrees(parts, leaves, type.trees);
    if (leaves.items.length) {
      const crowns = leaves.merge();
      owned.add(crowns);
      group.add(upClose(crowns));
    }
  }

  if (stage <= 8) {
    const site = siteBoard(parts, project, accent);
    add(site.board, site.board.material, site.board.material.map);
    beacon ??= site.beacon;
  }

  const solid = new THREE.Mesh(parts.merge(), solidMaterial);
  solid.castShadow = solid.receiveShadow = true;
  add(solid);
  group.updateMatrixWorld(true);

  const height = stage >= 7 ? top + type.rise : stage === 6 ? top : 1.2;
  const bounds = new THREE.Box3().setFromObject(solid);
  if (body) bounds.expandByObject(body);
  for (const x of [-YARD.x, YARD.x]) {
    bounds.expandByPoint(new THREE.Vector3(x, YARD.height, YARD.z).applyMatrix4(group.matrixWorld));
  }
  return {
    group, accent, bounds,
    beacon: beacon.applyMatrix4(group.matrixWorld),
    label: new THREE.Vector3(place.x, height + 1.3, place.z),
    center: new THREE.Vector3(place.x, height / 2, place.z),
    setLight(light) {
      if (facade) facade.emissiveIntensity = light;
      if (glowing) glowing.emissiveIntensity = GLOW.base + light * GLOW.gain;
    },
    // `on` is whether anything may move; called with false too, to stop it.
    move(time, dt, on) {
      for (const step of moving) step(time, on, dt);
    },
    dispose() {
      group.removeFromParent();
      for (const resource of owned) resource.dispose();
    },
  };
}
