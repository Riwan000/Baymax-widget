// One architecture per project type. Each must be recognisable at stage 7,
// half built, because that is where most projects are.
//
// A type's `build` gets a kit (see building.js): `parts` for solid pieces,
// `glow` for lit ones, `walls` for windowed blocks, `storeys` for those built in
// Blender, `moving` for what moves while someone works there. It
// returns where the beacon goes, if not on the site board.
import * as THREE from "./three.module.js";
import { ROOM_PATTERNS, hasKit } from "./kit.js";
import { COLOR, DEPTH, FLOOR, PLINTH, WIDTH } from "./site.js";
import { Parts, canvasTexture, solidMaterial } from "./parts.js";

const FRONT = DEPTH / 2;
const SIDE = WIDTH / 2;

// Any wider and a roof that also reaches forward covers the end of the site board.
const EAVES = 0.08;

const STONE = 0xb9b5a2;
const TIMBER = 0x7d4a28;
const TILE = 0x9c4a36;
const LAB = 0xc9d4d4;
const GALLERY = 0xe4ddcf;
const DARK = 0x16302a;

function door(parts, color, width = 0.85) {
  parts.box(color, width, 1.05, 0.1, 0, PLINTH + 0.52, FRONT + 0.03);
  parts.box(COLOR.trim, width + 0.3, 0.1, 0.5, 0, PLINTH + 1.15, FRONT + 0.2);
}

function flatRoof(parts, top, color, edge, width = WIDTH, depth = DEPTH) {
  parts.box(color, width + 0.24, 0.16, depth + 0.24, 0, top + 0.08, 0);
  parts.box(edge, width + 0.26, 0.07, depth + 0.26, 0, top + 0.02, 0);
}

const beaconPole = (parts, x, y, z) => {
  parts.pole(COLOR.trim, 0.05, 0.4, x, y + 0.2, z);
  return new THREE.Vector3(x, y + 0.45, z);
};

function sign(kit, { width, height, x, y, z, draw }) {
  const map = canvasTexture(384, Math.round((384 * height) / width), draw);
  const material = new THREE.MeshStandardMaterial({ map, emissiveMap: map, emissive: 0xffffff, emissiveIntensity: 0.45, roughness: 0.9 });
  const geometry = new THREE.BoxGeometry(width, height, 0.08);
  // Only the front carries the picture. The edges take the colour of its top
  // corner, or the name would show a second time, squashed, along the top.
  const { uv } = geometry.attributes;
  for (let i = 0; i < uv.count; i++) if (i < 16 || i > 19) uv.setXY(i, 0.01, 0.99);
  const mesh = new THREE.Mesh(geometry, material);
  mesh.position.set(x, y, z);
  kit.add(mesh, map, material);
}

// The storeys of the real thing, from the ground to where it is built to.
function raise(kit, type, roof) {
  const { builtTo, finished, seed } = kit;
  const floors = Math.round((builtTo - PLINTH) / FLOOR);
  const storeys = [["base", 0]];
  for (let i = 1; i < floors; i++) storeys.push([`floor-${(i - 1) % 2}`, PLINTH + i * FLOOR]);
  if (finished) storeys.push([roof, builtTo]);
  kit.storeys(type, storeys, Math.floor(seed * ROOM_PATTERNS));
}

// The same for those of one storey, whose roof is open until they are finished.
function cover(kit, type, open, roof) {
  kit.storeys(type, [["base", 0], [kit.finished ? roof : open, kit.top]], Math.floor(kit.seed * ROOM_PATTERNS));
}

function neutral(kit) {
  const { parts, glow, accent, top, builtTo, finished } = kit;
  if (hasKit("default")) {
    raise(kit, "default", "roof");
    glow.box(accent, 1.2, 0.03, 0.03, 0, PLINTH + 0.9, FRONT + 0.42);
    return finished ? beaconPole(parts, 1.2, top + 0.02, 0.9) : null;
  }
  kit.walls(WIDTH, DEPTH, builtTo - PLINTH);
  door(parts, accent);
  if (!finished) return null;
  flatRoof(parts, top, COLOR.roof, accent);
  parts.box(COLOR.trim, 0.9, 0.5, 0.7, -0.7, top + 0.4, -0.4);
  parts.pole(COLOR.scaffold, 0.24, 0.12, -0.7, top + 0.7, -0.4, 12);
  return beaconPole(parts, 0.9, top + 0.1, 0.6);
}

// A glass tower: neon up its corners, a terrace round the top floor, a mast.
function startup(kit) {
  if (!hasKit("startup")) return plainStartup(kit);
  const { parts, glow, accent, builtTo, finished, seed } = kit;
  const floors = Math.round((builtTo - PLINTH) / FLOOR);
  const middle = finished ? floors - 2 : floors - 1;
  const storeys = [["base", 0]];
  for (let i = 0; i < middle; i++) storeys.push([`floor-${i % 2}`, PLINTH + (i + 1) * FLOOR]);
  const shoulder = PLINTH + (middle + 1) * FLOOR;
  if (finished) storeys.push(["crown", shoulder]);
  kit.storeys("startup", storeys, Math.floor(seed * ROOM_PATTERNS));
  for (const x of [-1, 1]) {
    for (const z of [-1, 1]) glow.box(accent, 0.05, shoulder - PLINTH, 0.05, x * (SIDE + 0.1), (shoulder + PLINTH) / 2, z * (FRONT + 0.1));
  }
  glow.box(accent, 1.3, 0.035, 0.03, 0, PLINTH + 0.83, FRONT + 0.46);
  if (!finished) return null;
  nameSign(kit, shoulder + 0.27, FRONT + 0.06);
  return beaconPole(parts, 0.85, shoulder + FLOOR + 0.05, 0.55);
}

// The name of the company, lit, between two planks of the scaffold.
function nameSign(kit, y, z) {
  sign(kit, {
    width: 2.5, height: 0.4, x: 0, y, z,
    draw(ctx, w, h) {
      ctx.fillStyle = "#0b2b30";
      ctx.fillRect(0, 0, w, h);
      ctx.fillStyle = kit.accent;
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.font = `800 ${h * 0.68}px "Segoe UI", sans-serif`;
      ctx.fillText(kit.name, w / 2, h * 0.54, w - 30);
    },
  });
}

// Stands in while the real one is loading, or if it can't be.
function plainStartup(kit) {
  const { parts, glow, accent, top, builtTo, finished } = kit;
  const shoulder = finished ? top - FLOOR : builtTo;
  kit.walls(WIDTH, DEPTH, shoulder - PLINTH);
  for (const x of [-1, 1]) {
    for (const z of [-1, 1]) glow.box(accent, 0.13, shoulder - PLINTH + 0.12, 0.13, x * (SIDE + 0.03), (shoulder + PLINTH) / 2 + 0.06, z * (FRONT + 0.03));
  }
  door(parts, DARK, 1.1);
  glow.box(accent, 1.4, 0.07, 0.07, 0, PLINTH + 1.15, FRONT + 0.46);
  if (!finished) return null;
  const width = WIDTH * 0.7;
  const depth = DEPTH * 0.7;
  flatRoof(parts, shoulder, 0x1c4a50, 0x2a6a70);
  kit.walls(width, depth, FLOOR - 0.16, shoulder + 0.16);
  flatRoof(parts, top, 0x1c4a50, accent, width, depth);
  parts.pole(COLOR.steel, 0.04, 1.1, -0.5, top + 0.7, -0.3);
  glow.box(accent, 0.12, 0.12, 0.12, -0.5, top + 1.3, -0.3);
  nameSign(kit, shoulder - 0.8, FRONT + 0.08);
  return beaconPole(parts, 0.7, top + 0.1, 0.5);
}

// A stone office with a columned portico and the company flag.
const PORTICO = 1.5;
function plainClient({ parts, walls, builtTo }) {
  walls(WIDTH, DEPTH, builtTo - PLINTH);
  door(parts, DARK);
  // Shallow, because the docks begin half a step in front of the building.
  const z = FRONT + 0.13;
  // The wide gap in the middle is where the workers come out.
  for (const x of [-1.4, -0.75, 0.75, 1.4]) {
    parts.pole(STONE, 0.12, PORTICO, x, PORTICO / 2, z, 10);
    parts.box(STONE, 0.34, 0.1, 0.34, x, 0.05, z);
  }
  parts.box(STONE, WIDTH - 0.1, 0.2, 0.4, 0, PORTICO + 0.1, z);
  const half = SIDE - 0.1;
  const triangle = new THREE.Shape([new THREE.Vector2(-half, 0), new THREE.Vector2(half, 0), new THREE.Vector2(0, 0.42)]);
  parts.add(new THREE.ExtrudeGeometry(triangle, { depth: 0.36, bevelEnabled: false }), STONE, 0, PORTICO + 0.2, FRONT - 0.05);
}

function client(kit) {
  const { parts, accent, top, finished } = kit;
  const real = hasKit("client");
  if (real) raise(kit, "client", "roof");
  else plainClient(kit);

  const pole = { x: SIDE + 0.33, z: FRONT + 0.1, height: 3.5 };
  parts.pole(COLOR.steel, 0.04, pole.height, pole.x, pole.height / 2, pole.z);
  const cloth = new Parts();
  cloth.box(accent, 0.95, 0.55, 0.03, 0.49, 0, 0);
  cloth.box(0xffffff, 0.95, 0.12, 0.035, 0.49, 0, 0);
  const flag = new THREE.Mesh(cloth.merge(), solidMaterial);
  flag.position.set(pole.x, pole.height - 0.3, pole.z);
  flag.rotation.y = 0.25;
  kit.add(flag);
  kit.moving.push((time, on) => {
    if (on) flag.rotation.y = 0.25 + Math.sin(time * 2.4) * 0.3;
  });
  if (!finished) return null;
  if (!real) {
    flatRoof(parts, top, STONE, 0x8f8b7a);
    parts.box(0x8f8b7a, 1.2, 0.4, 0.9, -0.5, top + 0.35, -0.4);
  }
  return beaconPole(parts, 0.9, top + 0.1, 0.6);
}

// A workshop: pitched roof, garage door with light under it, a chimney.
const RIDGE = 1.25;
const PUFFS = 3;
const CHIMNEY = { x: -1.05, z: -0.75, rise: RIDGE + 0.35 };
function plainSide({ parts, walls, top, finished }) {
  walls(WIDTH, DEPTH, top - PLINTH);
  parts.box(0xd9c3a0, 1.7, 1.1, 0.08, 0, PLINTH + 0.67, FRONT + 0.03);
  for (let i = 0; i < 3; i++) parts.box(TIMBER, 1.7, 0.03, 0.1, 0, PLINTH + 0.42 + i * 0.27, FRONT + 0.04);

  // The ridge runs left to right, so the camera looks onto a whole slope.
  const reach = FRONT + 0.3;
  const slope = Math.hypot(reach, RIDGE);
  const tilt = Math.atan2(RIDGE, reach);
  const middle = top + RIDGE / 2;
  for (const way of [-1, 1]) {
    if (finished) {
      parts.box(TILE, WIDTH + EAVES, 0.1, slope + 0.08, 0, middle, (way * reach) / 2, [way * tilt, 0, 0]);
      continue;
    }
    for (let i = 0; i <= 4; i++) {
      parts.box(TIMBER, 0.12, 0.12, slope, -SIDE + 0.06 + (i * (WIDTH - 0.12)) / 4, middle, (way * reach) / 2, [way * tilt, 0, 0]);
    }
  }
  parts.box(TIMBER, WIDTH + 0.3, 0.12, 0.12, 0, top + RIDGE + 0.02, 0);
  const chimney = top + CHIMNEY.rise;
  parts.box(0x7a4638, 0.42, chimney - PLINTH, 0.42, CHIMNEY.x, (chimney + PLINTH) / 2, CHIMNEY.z);
  if (!finished) return;

  // Closes the triangle at each end.
  for (const x of [-1, 1]) {
    const gable = new THREE.BufferGeometry();
    const at = x * (SIDE - 0.02);
    const corners = [[at, top, -FRONT], [at, top, FRONT], [at, top + RIDGE * (FRONT / reach), 0]];
    if (x > 0) corners.reverse();
    gable.setAttribute("position", new THREE.Float32BufferAttribute(corners.flat(), 3));
    gable.computeVertexNormals();
    parts.add(gable, 0xa8683a);
  }
}

function side(kit) {
  const { parts, glow, top, finished } = kit;
  if (hasKit("side")) cover(kit, "side", "rafters", "roof");
  else plainSide(kit);
  glow.box(0xffb35c, 1.7, 0.1, 0.1, 0, PLINTH + 0.07, FRONT + 0.05);
  glow.box(0xffb35c, 0.16, 0.16, 0.16, 0, PLINTH + 1.4, FRONT + 0.14);
  if (!finished) return null;
  const ball = new THREE.SphereGeometry(0.2, 8, 6);
  const mist = new THREE.MeshStandardMaterial({ color: 0xcfd8d4, roughness: 1, transparent: true, opacity: 0.55 });
  const puffs = Array.from({ length: PUFFS }, () => {
    const puff = new THREE.Mesh(ball, mist);
    puff.visible = false;
    kit.add(puff, mist);
    return puff;
  });
  kit.moving.push((time, on) => puffs.forEach((puff, i) => {
    puff.visible = on;
    const age = (time * 0.35 + i / PUFFS) % 1;
    puff.position.set(CHIMNEY.x + age * 0.35, top + CHIMNEY.rise + 0.1 + age * 1.1, CHIMNEY.z);
    // Swells, then thins out to nothing instead of popping.
    puff.scale.setScalar(0.4 + Math.sin(age * Math.PI) * 0.8);
  }));
  return beaconPole(parts, 0.9, top + RIDGE, 0);
}

// A low lab: an observatory dome with a lit slit, a dish, tanks beside it.
const DOME = { x: -0.55, z: -0.05, radius: 1.1 };
function plainResearch({ parts, accent, walls, top, finished }) {
  walls(WIDTH, DEPTH, top - PLINTH);
  door(parts, accent);
  flatRoof(parts, top, LAB, 0x8fa3a5);
  const base = top + 0.16;
  parts.pole(0x8fa3a5, DOME.radius + 0.08, 0.14, DOME.x, base + 0.07, DOME.z, 24);
  if (finished) {
    parts.add(new THREE.SphereGeometry(DOME.radius, 22, 9, 0, Math.PI * 2, 0, Math.PI / 2), LAB, DOME.x, base + 0.1, DOME.z);
  } else {
    for (let i = 0; i < 4; i++) {
      const arch = new THREE.TorusGeometry(DOME.radius, 0.045, 5, 14, Math.PI);
      arch.rotateY((i * Math.PI) / 4);
      parts.add(arch, COLOR.steel, DOME.x, base + 0.1, DOME.z);
    }
  }
  for (const z of [-0.95, -0.15]) {
    parts.pole(LAB, 0.32, 1.3, -SIDE - 0.62, 0.65, z, 14);
    parts.pole(accent, 0.33, 0.12, -SIDE - 0.62, 1.0, z, 14);
  }
}

function research(kit) {
  const { parts, glow, accent, top, finished } = kit;
  const base = top + 0.16;
  if (hasKit("research")) cover(kit, "research", "ribs", "dome");
  else plainResearch(kit);
  if (finished) {
    const slit = new THREE.TorusGeometry(DOME.radius, 0.08, 6, 10, Math.PI / 2);
    slit.rotateY(-Math.PI / 2);
    glow.add(slit, accent, DOME.x, base + 0.1, DOME.z);
  }

  const mast = { x: 1.05, z: -0.6 };
  parts.pole(COLOR.steel, 0.06, 0.6, mast.x, base + 0.3, mast.z);
  const bowl = new Parts();
  // A shallow bowl, wide end up, tipped towards the sky in front.
  const cup = new THREE.CylinderGeometry(0.5, 0.08, 0.24, 16);
  cup.rotateX(0.9);
  bowl.add(cup, accent, 0, 0.1, 0.08);
  bowl.pole(COLOR.steel, 0.025, 0.5, 0, 0.3, 0.33, 5, [0.9, 0, 0]);
  const dish = new THREE.Mesh(bowl.merge(), solidMaterial);
  dish.position.set(mast.x, base + 0.6, mast.z);
  dish.rotation.y = kit.seed * 2 - 1;
  kit.add(dish);
  kit.moving.push((time, on, dt) => {
    if (on) dish.rotation.y += dt * 0.5;
  });
  return finished ? beaconPole(parts, 1.2, base, 0.7) : null;
}

// A gallery: glass front, deep overhang, a lit billboard of the work.
const OVERHANG = { open: 0.12, finished: 0.55 };
function plainPortfolio({ parts, glow, walls, top, overhang }) {
  walls(WIDTH, DEPTH, top - PLINTH);
  const pane = { width: 1.25, height: top - PLINTH - 0.35 };
  for (const x of [-1, 1]) {
    glow.box(0xffe3c9, pane.width, pane.height, 0.06, x * 0.98, PLINTH + 0.12 + pane.height / 2, FRONT + 0.02);
    for (const bar of [-0.5, 0, 0.5]) parts.box(DARK, 0.05, pane.height, 0.1, x * 0.98 + bar * pane.width, PLINTH + 0.12 + pane.height / 2, FRONT + 0.03);
  }
  parts.box(DARK, 0.6, 1.15, 0.08, 0, PLINTH + 0.58, FRONT + 0.03);
  parts.box(GALLERY, WIDTH + EAVES, 0.18, DEPTH + 0.2 + overhang, 0, top + 0.09, overhang / 2);
}

function portfolio(kit) {
  const { parts, glow, accent, top, finished } = kit;
  const overhang = finished ? OVERHANG.finished : OVERHANG.open;
  if (hasKit("portfolio")) {
    cover(kit, "portfolio", "deck", "roof");
    if (finished) glow.box(accent, WIDTH + EAVES, 0.04, 0.03, 0, top + 0.09, FRONT + 0.11 + overhang);
  } else {
    plainPortfolio({ ...kit, overhang });
    parts.box(accent, WIDTH + EAVES, 0.06, 0.04, 0, top + 0.09, FRONT + 0.1 + overhang);
  }
  const board = { width: 2.5, height: 1.2, y: top + 0.95, z: 0.55 };
  for (const x of [-0.9, 0.9]) parts.box(COLOR.steel, 0.08, 0.9, 0.08, x, top + 0.5, board.z - 0.1);
  parts.box(DARK, board.width + 0.14, board.height + 0.14, 0.06, 0, board.y, board.z - 0.06);
  sign(kit, {
    width: board.width, height: board.height, x: 0, y: board.y, z: board.z,
    draw(ctx, w, h) {
      ctx.fillStyle = "#fff4ea";
      ctx.fillRect(0, 0, w, h);
      // An abstract landscape: no two projects get the same hills.
      const strip = h * 0.68;
      ctx.fillStyle = "#ffc9a8";
      ctx.fillRect(0, 0, w, strip);
      ctx.fillStyle = "#fff0c2";
      ctx.beginPath();
      ctx.arc(w * (0.2 + kit.seed * 0.6), strip * 0.42, strip * 0.22, 0, Math.PI * 2);
      ctx.fill();
      ["#ff8a7a", "#b7566a"].forEach((hill, i) => {
        const peak = ((kit.seed * (i + 3) * 7) % 1) * w;
        ctx.fillStyle = hill;
        ctx.beginPath();
        ctx.moveTo(peak - w * 0.55, strip);
        ctx.lineTo(peak, strip * (0.35 + i * 0.22));
        ctx.lineTo(peak + w * 0.55, strip);
        ctx.fill();
      });
      ctx.fillStyle = "#3a2430";
      ctx.textAlign = "center";
      ctx.textBaseline = "middle";
      ctx.font = `800 ${h * 0.22}px "Segoe UI", sans-serif`;
      ctx.fillText(kit.name, w / 2, h * 0.85, w - 24);
    },
  });
  return finished ? beaconPole(parts, 1.35, top + 0.18, -0.9) : null;
}

const LEFT_TREES = [[-2.4, 0.75, 1], [-2.45, -0.75, 0.85]];

// `low` buildings get their walls at once: with a floor or two, half of them
// would be nothing to recognise. `rise` is what stands above the walls. A skin
// is one window tile: where the window sits in it, which of the 16 are lit (row
// by row), and the colours of the wall and of a lit and an unlit window.
export const TYPES = {
  default: {
    floors: seed => 2 + Math.floor(seed * 3), floorHeight: FLOOR, rise: 0, build: neutral, trees: LEFT_TREES,
    skin: { wall: "#3f6a5b", on: "#2a4d41", off: "#17342a", light: "#ffdf9e", at: [0.2, 0.18, 0.6, 0.56], lit: "0000000000111111" },
  },
  startup: {
    floors: () => 4, floorHeight: FLOOR, rise: 0, build: startup, trees: LEFT_TREES,
    skin: { wall: "#123c44", on: "#2f8190", off: "#1e5560", light: "#a9f7ea", at: [0.05, 0.05, 0.9, 0.9], lit: "1101111001111011" },
  },
  client: {
    floors: () => 3, floorHeight: FLOOR, rise: 0, build: client, trees: LEFT_TREES, scaffoldFrom: PORTICO + 0.6,
    skin: { wall: "#b5b09c", on: "#5b7283", off: "#41535f", light: "#ffe6b0", at: [0, 0.3, 1, 0.42], lit: "1111001111111100" },
  },
  side: {
    floors: () => 1, floorHeight: 1.6, low: true, rise: RIDGE, build: side, trees: LEFT_TREES,
    skin: { wall: "#a8683a", on: "#6b4a34", off: "#4a3222", light: "#ffb765", at: [0.2, 0.25, 0.6, 0.36], lit: "1010010110100101", boards: "#8f5630" },
  },
  research: {
    floors: () => 1, floorHeight: 1.4, low: true, rise: DOME.radius + 0.2, build: research, trees: [[-2.4, -1.9, 0.8]],
    skin: { wall: "#c3cfd0", on: "#5d6b80", off: "#465262", light: "#cdbcff", at: [0, 0.32, 1, 0.24], lit: "1111111100111111" },
  },
  portfolio: {
    floors: () => 1, floorHeight: 1.9, low: true, rise: 1.6, build: portfolio, trees: LEFT_TREES,
    skin: { wall: "#d9d2c4", on: "#a59a8a", off: "#8b8172", light: "#ffe3c9", at: [0.3, 0.2, 0.4, 0.3], lit: "0101101001011010" },
  },
};
