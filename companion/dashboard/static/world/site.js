// What stands on a plot whatever the project's type: the building site's stakes,
// frame, crane and board, and the measurements every type is built to.
import * as THREE from "./three.module.js";
import { kitShape } from "./kit.js";
import { Parts, canvasTexture, solidMaterial } from "./parts.js";
import { STAGE_NAME, STAGE_NOTE } from "./palette.js";

export const WIDTH = 3.4;
export const DEPTH = 3.0;
export const PLINTH = 0.3;
export const FLOOR = 1.1;
export const TAU = Math.PI * 2;
export const COLOR = {
  steel: 0x8c9ba3, crane: 0xf2b632, wood: 0x8a5a36, paper: 0xf4f1e6, flag: 0xff7a2f,
  line: 0xffe6a0, rebar: 0x9a5a38, scaffold: 0xb8c2c8, plank: 0x9c7348, leaf: 0x2fae6b,
  bark: 0x5a3b26, plinth: 0x1c4234, trim: 0x2f5a4a, roof: 0x3c6b5a, screen: 0x0b2b22,
  blueprint: 0x2a65b0, blueprintLine: 0xd6e8ff,
};

export function addStakes(parts) {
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

export function addTable(parts, stage) {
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

export function addBlueprint(parts) {
  parts.box(COLOR.blueprint, WIDTH * 0.95, 0.03, DEPTH * 0.95, 0, 0.02, 0);
  const line = (w, d, x, z) => parts.box(COLOR.blueprintLine, w, 0.012, d, x, 0.045, z);
  for (const side of [-1, 1]) {
    line(WIDTH * 0.8, 0.05, 0, side * DEPTH * 0.38);
    line(0.05, DEPTH * 0.76, side * WIDTH * 0.4, 0);
  }
  line(0.05, DEPTH * 0.76, -0.3, 0);
  line(WIDTH * 0.45, 0.05, 0.6, 0.2);
}

export function addRebar(parts) {
  for (const x of [-1, 0, 1]) {
    for (const z of [-1, 0, 1]) {
      parts.pole(COLOR.rebar, 0.04, 0.9, x * (WIDTH / 2 - 0.35), PLINTH + 0.45, z * (DEPTH / 2 - 0.35), 5);
    }
  }
}

export function addFrame(parts, from, top) {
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

// `from` is where it starts: a client's portico is in the way lower down.
export function addScaffold(parts, top, from = PLINTH) {
  const z = DEPTH / 2 + 0.32;
  // The gap in the middle is the door.
  for (const x of [-1.45, -0.75, 0.75, 1.45]) {
    parts.pole(COLOR.scaffold, 0.035, top - from, x, (top + from) / 2, z, 5);
  }
  for (let y = PLINTH + FLOOR; y < top; y += FLOOR) if (y > Math.max(from, PLINTH + FLOOR)) parts.box(COLOR.plank, 3.1, 0.06, 0.34, 0, y, z);
}

const TREE_SIZE = 1.05;
// On the left and behind: the crates have the right-hand side. The leaves go to
// `leaves`, which are only drawn up close.
export function addTrees(parts, leaves, spots) {
  const tree = kitShape("props", "tree");
  for (const [x, z, size] of spots) {
    if (tree) {
      const at = [x, 0, z, size * TREE_SIZE, x * 7 + z * 3];
      parts.shape(tree, ...at);
      leaves.shape(kitShape("props", "tree-fine"), ...at);
      continue;
    }
    parts.pole(COLOR.bark, 0.09, 0.7, x, 0.35, z);
    parts.add(new THREE.IcosahedronGeometry(0.55 * size, 1), COLOR.leaf, x, 0.7 + 0.45 * size, z);
  }
}

export function craneBase(parts, top) {
  // Just clear of the frame: any taller and it covers the row behind.
  const mast = top + 0.75;
  // Behind the middle, in line with the gap between the workers of the building
  // behind. At the corner, where it was first, it stood in front of one.
  const x = 0;
  const z = -DEPTH / 2 - 0.45;
  parts.box(COLOR.steel, 0.75, 0.2, 0.75, x, 0.1, z);
  parts.box(COLOR.crane, 0.24, mast, 0.24, x, mast / 2, z);
  return new THREE.Vector3(x, mast, z);
}

export function craneJib(position) {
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

export function siteBoard(parts, project, accent) {
  // Beside the building and above the docks, so no worker stands in front.
  const x = -WIDTH / 2 - 0.8;
  const z = DEPTH / 2 + 0.1;
  for (const side of [-0.55, 0.55]) parts.pole(COLOR.wood, 0.05, 2.5, x + side, 1.25, z);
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
  board.position.set(x, 2.1, z + 0.06);
  return { board, beacon: new THREE.Vector3(x + 0.55, 2.65, z) };
}
