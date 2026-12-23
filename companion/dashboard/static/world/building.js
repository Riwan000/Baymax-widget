// Builds one project's plot at its stage.
//
// Every beam and plank is baked into a single mesh with vertex colours. The
// prototype gave each part its own mesh, about 80 draw calls per building,
// which is fine for 6 projects and hopeless for 100.
import * as THREE from "./three.module.js";
import { STAGE_NAME, STAGE_NOTE, TYPE_ACCENT } from "./palette.js";

const WIDTH = 3.4;
const DEPTH = 3.0;
const PLINTH = 0.3;
const FLOOR = 1.1;
const TAU = Math.PI * 2;

const COLOR = {
  steel: 0x8c9ba3, crane: 0xf2b632, wood: 0x8a5a36, paper: 0xf4f1e6, flag: 0xff7a2f,
  line: 0xffe6a0, rebar: 0x9a5a38, scaffold: 0xb8c2c8, plank: 0x9c7348, leaf: 0x2fae6b,
  bark: 0x5a3b26, plinth: 0x1c4234, trim: 0x2f5a4a, roof: 0x3c6b5a, screen: 0x0b2b22,
  blueprint: 0x2a65b0, blueprintLine: 0xd6e8ff,
};

const solidMaterial = new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.75 });

// Stable per-project variety, so a building looks the same after a restart.
function seedOf(text) {
  let hash = 2166136261;
  for (let i = 0; i < text.length; i++) hash = Math.imul(hash ^ text.charCodeAt(i), 16777619);
  return (hash >>> 0) / 4294967296;
}

class Parts {
  constructor() {
    this.items = [];
  }

  add(geometry, color, x = 0, y = 0, z = 0, rotation = null) {
    const flat = geometry.index ? geometry.toNonIndexed() : geometry;
    if (flat !== geometry) geometry.dispose();
    if (rotation) flat.applyMatrix4(new THREE.Matrix4().makeRotationFromEuler(new THREE.Euler(...rotation)));
    flat.translate(x, y, z);
    this.items.push({ geometry: flat, color: new THREE.Color(color) });
  }

  box(color, w, h, d, x, y, z, rotation) {
    this.add(new THREE.BoxGeometry(w, h, d), color, x, y, z, rotation);
  }

  pole(color, radius, height, x, y, z, sides = 6, rotation) {
    this.add(new THREE.CylinderGeometry(radius, radius, height, sides), color, x, y, z, rotation);
  }

  merge() {
    const count = this.items.reduce((sum, item) => sum + item.geometry.attributes.position.count, 0);
    const position = new Float32Array(count * 3);
    const normal = new Float32Array(count * 3);
    const color = new Float32Array(count * 3);
    let at = 0;
    for (const item of this.items) {
      const { position: p, normal: n } = item.geometry.attributes;
      position.set(p.array, at * 3);
      normal.set(n.array, at * 3);
      for (let i = 0; i < p.count; i++) item.color.toArray(color, (at + i) * 3);
      at += p.count;
      item.geometry.dispose();
    }
    this.items = [];
    const merged = new THREE.BufferGeometry();
    merged.setAttribute("position", new THREE.BufferAttribute(position, 3));
    merged.setAttribute("normal", new THREE.BufferAttribute(normal, 3));
    merged.setAttribute("color", new THREE.BufferAttribute(color, 3));
    return merged;
  }
}

function canvasTexture(width, height, draw) {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  draw(canvas.getContext("2d"), width, height);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.anisotropy = 4;
  return texture;
}

// One tile is one window: a floor high and a sixth of the front wide. Walls
// repeat it, so a taller building has more windows, not stretched ones.
const TILES = 4;
function windowTextures() {
  const lit = [];
  for (let i = 0; i < TILES * TILES; i++) lit.push(seedOf(`window${i}`) > 0.38);
  const paint = (wall, on, off) => canvasTexture(256, 256, (ctx, w, h) => {
    ctx.fillStyle = wall;
    ctx.fillRect(0, 0, w, h);
    const cell = w / TILES;
    lit.forEach((isLit, i) => {
      ctx.fillStyle = isLit ? on : off;
      ctx.fillRect((i % TILES) * cell + cell * 0.2, Math.floor(i / TILES) * cell + cell * 0.18, cell * 0.6, cell * 0.56);
    });
  });
  const map = paint("#3f6a5b", "#2a4d41", "#17342a");
  const glow = paint("#000000", "#ffdf9e", "#000000");
  for (const texture of [map, glow]) texture.wrapS = texture.wrapT = THREE.RepeatWrapping;
  return { map, glow };
}
let sharedWindows = null;

function walls(height, seed) {
  sharedWindows ??= windowTextures();
  const geometry = new THREE.BoxGeometry(WIDTH, height, DEPTH);
  const uv = geometry.attributes.uv;
  const offset = Math.floor(seed * TILES) / TILES;
  for (let i = 0; i < uv.count; i++) {
    // Faces 0-1 are the sides, 4-5 front and back; the roof slab hides 2-3.
    const across = i < 8 ? DEPTH : WIDTH;
    uv.setXY(i, offset + (uv.getX(i) * across) / (0.57 * TILES), offset + (uv.getY(i) * height) / (FLOOR * TILES));
  }
  geometry.translate(0, PLINTH + height / 2, 0);
  const material = new THREE.MeshStandardMaterial({
    map: sharedWindows.map, emissiveMap: sharedWindows.glow, emissive: 0xffffff,
    emissiveIntensity: 0, roughness: 0.7,
  });
  const mesh = new THREE.Mesh(geometry, material);
  mesh.castShadow = mesh.receiveShadow = true;
  return mesh;
}

function addStakes(parts) {
  const x = WIDTH / 2 + 0.3;
  const z = DEPTH / 2 + 0.3;
  for (const [sx, sz] of [[-1, -1], [1, -1], [1, 1], [-1, 1]]) {
    parts.pole(COLOR.wood, 0.05, 0.8, sx * x, 0.4, sz * z);
    parts.box(COLOR.flag, 0.34, 0.2, 0.03, sx * x + 0.18, 0.7, sz * z);
  }
  for (const side of [-1, 1]) {
    parts.box(COLOR.line, x * 2, 0.03, 0.03, 0, 0.45, side * z);
    parts.box(COLOR.line, 0.03, 0.03, z * 2, side * x, 0.45, 0);
  }
}

function addTable(parts, stage) {
  parts.box(COLOR.wood, 1.7, 0.08, 1.0, 0, 0.74, 0.3);
  for (const [x, z] of [[-0.75, -0.4], [0.75, -0.4], [-0.75, 0.4], [0.75, 0.4]]) {
    parts.box(COLOR.wood, 0.08, 0.7, 0.08, x, 0.35, 0.3 + z);
  }
  const sheets = stage >= 3 ? 4 : 1;
  for (let i = 0; i < sheets; i++) {
    parts.box(COLOR.paper, 0.36, 0.015, 0.48, -0.55 + i * 0.33, 0.79 + i * 0.004, 0.36, [0, (i % 2 ? 1 : -1) * 0.18, 0]);
  }
  if (stage >= 3) parts.pole(COLOR.blueprint, 0.07, 0.9, 0.25, 0.86, -0.05, 10, [0, 0, Math.PI / 2]);
}

function addBlueprint(parts) {
  parts.box(COLOR.blueprint, WIDTH * 0.95, 0.03, DEPTH * 0.95, 0, 0.02, 0);
  const line = (w, d, x, z) => parts.box(COLOR.blueprintLine, w, 0.012, d, x, 0.045, z);
  for (const side of [-1, 1]) {
    line(WIDTH * 0.8, 0.05, 0, side * DEPTH * 0.38);
    line(0.05, DEPTH * 0.76, side * WIDTH * 0.4, 0);
  }
  line(0.05, DEPTH * 0.76, -0.3, 0);
  line(WIDTH * 0.45, 0.05, 0.6, 0.2);
}

function addRebar(parts) {
  for (const x of [-1, 0, 1]) {
    for (const z of [-1, 0, 1]) {
      parts.pole(COLOR.rebar, 0.04, 0.9, x * (WIDTH / 2 - 0.35), PLINTH + 0.45, z * (DEPTH / 2 - 0.35), 5);
    }
  }
}

function addFrame(parts, from, top) {
  const height = top - from;
  for (const x of [-WIDTH / 2, 0, WIDTH / 2]) {
    for (const z of [-DEPTH / 2, DEPTH / 2]) parts.box(COLOR.steel, 0.12, height, 0.12, x, from + height / 2, z);
  }
  for (let y = PLINTH + FLOOR; y <= top + 0.01; y += FLOOR) {
    if (y < from) continue;
    for (const side of [-1, 1]) {
      parts.box(COLOR.steel, WIDTH, 0.1, 0.1, 0, y, (side * DEPTH) / 2);
      parts.box(COLOR.steel, 0.1, 0.1, DEPTH, (side * WIDTH) / 2, y, 0);
    }
  }
}

function addScaffold(parts, top) {
  const z = DEPTH / 2 + 0.32;
  for (let i = 0; i <= 3; i++) {
    parts.pole(COLOR.scaffold, 0.035, top - PLINTH, -WIDTH / 2 + 0.75 + i * 0.85, PLINTH + (top - PLINTH) / 2, z, 5);
  }
  for (let y = PLINTH + FLOOR; y < top; y += FLOOR) parts.box(COLOR.plank, 2.75, 0.06, 0.34, -WIDTH / 2 + 2.02, y, z);
}

function addRoof(parts, top, accent) {
  parts.box(COLOR.roof, WIDTH + 0.24, 0.16, DEPTH + 0.24, 0, top + 0.08, 0);
  parts.box(accent, WIDTH + 0.26, 0.07, DEPTH + 0.26, 0, top + 0.02, 0);
  parts.box(COLOR.trim, 0.9, 0.5, 0.7, -0.7, top + 0.4, -0.4);
  parts.pole(COLOR.scaffold, 0.24, 0.12, -0.7, top + 0.7, -0.4, 12);
}

function addDoor(parts, accent) {
  parts.box(accent, 0.85, 1.05, 0.1, 0.9, PLINTH + 0.52, DEPTH / 2 + 0.03);
  parts.box(COLOR.trim, 1.15, 0.1, 0.5, 0.9, PLINTH + 1.15, DEPTH / 2 + 0.2);
}

function addTrees(parts) {
  for (const [x, z, size] of [[-2.35, 0.7, 1], [2.35, 0.9, 0.85], [2.4, -0.9, 1.1]]) {
    parts.pole(COLOR.bark, 0.09, 0.7, x, 0.35, z);
    parts.add(new THREE.IcosahedronGeometry(0.55 * size, 1), COLOR.leaf, x, 0.7 + 0.45 * size, z);
  }
}

function craneBase(parts, top) {
  const mast = top + 1.7;
  const x = WIDTH / 2 + 0.75;
  const z = -DEPTH / 2 - 0.35;
  parts.box(COLOR.steel, 0.75, 0.2, 0.75, x, 0.1, z);
  parts.box(COLOR.crane, 0.24, mast, 0.24, x, mast / 2, z);
  return new THREE.Vector3(x, mast, z);
}

function craneJib(position) {
  const parts = new Parts();
  parts.box(COLOR.crane, 4.2, 0.18, 0.18, -1.4, 0, 0);
  parts.box(COLOR.steel, 0.55, 0.42, 0.42, 0.85, -0.12, 0);
  parts.box(COLOR.crane, 0.36, 0.36, 0.36, 0, -0.26, 0.24);
  parts.box(COLOR.line, 0.03, 0.9, 0.03, -2.4, -0.55, 0);
  parts.box(COLOR.crane, 0.18, 0.18, 0.18, -2.4, -1.05, 0);
  const jib = new THREE.Mesh(parts.merge(), solidMaterial);
  jib.position.copy(position);
  // It swings, and shadows are only redrawn when a building changes.
  jib.castShadow = false;
  return jib;
}

function siteBoard(parts, project, accent) {
  const x = -WIDTH / 2 + 0.25;
  const z = DEPTH / 2 + 0.75;
  for (const side of [-0.55, 0.55]) parts.pole(COLOR.wood, 0.05, 1.9, x + side, 0.95, z);
  const texture = canvasTexture(320, 176, (ctx, w, h) => {
    ctx.fillStyle = "#f2efe4";
    ctx.fillRect(0, 0, w, h);
    ctx.fillStyle = accent;
    ctx.fillRect(0, 0, w, 18);
    ctx.textAlign = "center";
    ctx.fillStyle = "#1b2a24";
    const font = (weight, size) => { ctx.font = `${weight} ${size}px "Segoe UI", sans-serif`; };
    font(800, 50);
    ctx.fillText(`S${project.stage.id} ${STAGE_NAME[project.stage.id].toUpperCase()}`, w / 2, 74, w - 24);
    font(700, 30);
    ctx.fillText(project.name, w / 2, 116, w - 24);
    font(600, 22);
    ctx.fillStyle = "#6a7a72";
    ctx.fillText(STAGE_NOTE[project.stage.source] ?? "", w / 2, 152, w - 24);
  });
  const board = new THREE.Mesh(
    // A thin box, not a two-sided plane, whose back would show mirrored text.
    new THREE.BoxGeometry(1.5, 0.82, 0.04),
    new THREE.MeshStandardMaterial({
      map: texture, emissiveMap: texture, emissive: 0xffffff, emissiveIntensity: 0.25,
      roughness: 0.9,
    }),
  );
  board.position.set(x, 1.5, z + 0.06);
  return { board, beacon: new THREE.Vector3(x + 0.55, 2.05, z) };
}

export function createBuilding(project, place) {
  const { id: stage, progress } = project.stage;
  const accent = TYPE_ACCENT[project.type] ?? TYPE_ACCENT.default;
  const seed = seedOf(project.id);
  const floors = 3 + Math.floor(seed * 3);
  const top = PLINTH + floors * FLOOR;
  const parts = new Parts();
  const group = new THREE.Group();
  group.position.set(place.x, 0, place.z);
  // Fronts face the plaza, where the workers will be.
  group.rotation.y = place.angle + Math.PI;

  if (stage <= 4) addStakes(parts);
  if (stage >= 2 && stage <= 5) {
    if (stage === 5) addRebar(parts);
    else addTable(parts, stage);
  }
  if (stage === 4) addBlueprint(parts);
  if (stage >= 5) parts.box(COLOR.plinth, WIDTH + 0.4, PLINTH, DEPTH + 0.4, 0, PLINTH / 2, 0);

  let facade = null;
  let builtTo = PLINTH;
  if (stage >= 7) {
    // Whole floors only: half a window reads as a glitch, not as progress.
    const built = stage === 7 ? Math.min(floors - 1, Math.max(1, Math.round(floors * progress))) : floors;
    builtTo = PLINTH + built * FLOOR;
    facade = walls(builtTo - PLINTH, seed);
    group.add(facade);
    addDoor(parts, accent);
    if (stage === 7) parts.box(COLOR.plinth, WIDTH + 0.06, 0.1, DEPTH + 0.06, 0, builtTo + 0.05, 0);
    else addRoof(parts, top, accent);
  }
  let jib = null;
  if (stage === 6 || stage === 7) {
    addFrame(parts, builtTo, top);
    jib = craneJib(craneBase(parts, top));
    jib.rotation.y = seed * TAU;
    group.add(jib);
  }
  if (stage === 7 || stage === 8) addScaffold(parts, top);
  if (stage === 9) addTrees(parts);

  // The beacon sits on the site board until the building is finished.
  let beacon = new THREE.Vector3(0.9, top + 0.55, 0.6);
  let board = null;
  if (stage >= 8) parts.pole(COLOR.trim, 0.05, 0.4, 0.9, top + 0.3, 0.6);
  if (stage <= 8) {
    const site = siteBoard(parts, project, accent);
    board = site.board;
    group.add(board);
    if (stage < 8) beacon = site.beacon;
  }

  const solid = new THREE.Mesh(parts.merge(), solidMaterial);
  solid.castShadow = solid.receiveShadow = true;
  group.add(solid);
  group.updateMatrixWorld(true);

  const height = stage >= 6 ? top : 1.2;
  const bounds = new THREE.Box3().setFromObject(solid);
  return {
    group, facade, jib, accent, bounds,
    beacon: beacon.applyMatrix4(group.matrixWorld),
    label: new THREE.Vector3(place.x, height + 1.3, place.z),
    center: new THREE.Vector3(place.x, height / 2, place.z),
    dispose() {
      group.removeFromParent();
      solid.geometry.dispose();
      jib?.geometry.dispose();
      if (facade) {
        facade.geometry.dispose();
        facade.material.dispose();
      }
      if (board) {
        board.geometry.dispose();
        board.material.map.dispose();
        board.material.dispose();
      }
    },
  };
}
