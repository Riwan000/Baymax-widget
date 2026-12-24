// The buildings made in Blender (tools/world3d/build_buildings.py): loading,
// stacking their storeys, and their windows.
//
// Every building with the same storeys shares one shape in graphics memory, so
// a hundred of them cost little more than one. None of these are ever freed.
import * as THREE from "./three.module.js";
import { loadModel } from "./models.js";
import { mergeShapes } from "./parts.js";

const LIT_SHARE = 0.65;
// Lamps are not all the same: warm white, warmer, and a cooler office.
const LAMPS = [[1, 0.6, 0.27], [1, 0.5, 0.18], [0.9, 0.76, 0.52]];
const LAMP_POWER = 0.8;
export const ROOM_PATTERNS = 4;
const CORNERS_PER_BAY = 12;
const BAYS_PER_ROOM = 2;
const NEXT_TO = 0.12;

// What the glass mirrors. Shared by every window, and follows the clock.
const air = { airTop: { value: new THREE.Color() }, airHorizon: { value: new THREE.Color() } };
export function setAir({ top, horizon }) {
  air.airTop.value.setRGB(...top, THREE.SRGBColorSpace);
  air.airHorizon.value.setRGB(...horizon, THREE.SRGBColorSpace);
}

const PASSED = "varying vec3 vLamp;\nvarying vec3 vRoom;\nvarying vec3 vInward;";
// How bright the room is where the eye's line through the window ends: on the
// back wall, the floor, the ceiling or a side. Without it a lit window looked
// like a sheet of beige paint. `room` is where in the room's front this is, from
// 0 to 1 across and up, and how wide the room is.
const ROOM = `
  float roomShade(vec3 room, vec3 inward) {
    vec3 way = inward / vec3(room.z, 0.95, 1.1);
    vec3 to = (step(0.0, way) - vec3(room.xy, 0.0)) / (way + vec3(1e-5));
    float reach = min(to.z, min(to.x, to.y));
    vec3 hit = vec3(room.xy, 0.0) + way * reach;
    float deep = 1.0 - 0.45 * hit.z;
    if (reach == to.y) {
      if (way.y < 0.0) return (0.3 + 0.2 * step(abs(hit.x - 0.5), 0.3) * step(abs(hit.z - 0.55), 0.25)) * deep;
      return 0.8 + 2.2 * step(abs(hit.x - 0.5), 0.08) * step(abs(hit.z - 0.5), 0.35);
    }
    if (reach == to.x) return (0.45 + 0.35 * hit.y) * deep;
    // The back wall: a shelf, a picture and a desk stand against the light.
    float shelf = step(abs(hit.x - 0.2), 0.11) * step(hit.y, 0.72);
    float picture = step(abs(hit.x - 0.62), 0.13) * step(abs(hit.y - 0.62), 0.12);
    float desk = step(abs(hit.x - 0.66), 0.22) * step(hit.y, 0.32);
    return (0.62 + 0.4 * hit.y) * (1.0 - 0.6 * max(shelf, desk) - 0.35 * picture);
  }`;

// One per building, because each has its own light. The sky is worked out, not
// taken from a picture of the surroundings, which would cost graphics memory and
// have to be redrawn as the day goes by.
export function windowMaterial() {
  const made = new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.22, emissive: 0xffffff, emissiveIntensity: 0 });
  made.onBeforeCompile = shader => {
    Object.assign(shader.uniforms, air);
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", `#include <common>\nattribute vec3 lamp;\nattribute vec3 room;\n${PASSED}`)
      .replace("#include <begin_vertex>", `#include <begin_vertex>
        vLamp = lamp;
        vRoom = room;
        vec3 inward = position - (inverse(modelMatrix) * vec4(cameraPosition, 1.0)).xyz;
        vec3 across = normalize(vec3(normal.z, 0.0, -normal.x));
        vInward = vec3(dot(inward, across), inward.y, -dot(inward, normal));`);
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", `#include <common>\n${PASSED}\nuniform vec3 airTop;\nuniform vec3 airHorizon;\n${ROOM}`)
      .replace("#include <emissivemap_fragment>", "totalEmissiveRadiance *= vLamp * roomShade(vRoom, vInward);")
      .replace("#include <opaque_fragment>", `
        vec3 toEye = normalize(vViewPosition);
        float climb = dot(reflect(-toEye, normal), normalize((viewMatrix * vec4(0.0, 1.0, 0.0, 0.0)).xyz));
        // Below the horizon it mirrors the land, which is darker than the sky.
        vec3 seen = mix(airHorizon, airTop, sqrt(abs(climb))) * (climb < 0.0 ? 0.6 : 1.0);
        float graze = pow(1.0 - clamp(dot(toEye, normal), 0.0, 1.0), 4.0);
        outgoingLight += seen * (0.2 + 0.6 * graze) * (0.4 + 0.6 * smoothstep(0.0, 0.05, vColor.g));
        #include <opaque_fragment>`);
  };
  made.customProgramCacheKey = () => "window";
  return made;
}

const share = geometry => {
  geometry.userData.shared = true;
  return geometry;
};

// Pairs of bays next to each other in one wall make a room.
function roomsOf({ index, attributes: { position, normal } }) {
  const rooms = [];
  for (let first = 0; first < index.count; first += CORNERS_PER_BAY) {
    const corners = Array.from({ length: CORNERS_PER_BAY }, (_, i) => index.getX(first + i));
    // The way the wall runs, seen from outside: the panes themselves lean a bit.
    const alongX = Math.abs(normal.getZ(corners[0])) > 0.7;
    const way = Math.sign(alongX ? normal.getZ(corners[0]) : -normal.getX(corners[0]));
    const across = i => way * (alongX ? position.getX(i) : position.getZ(i));
    const from = Math.min(...corners.map(across));
    const to = Math.max(...corners.map(across));
    const wall = `${alongX}${way}`;
    const last = rooms.at(-1);
    if (last?.wall === wall && last.bays < BAYS_PER_ROOM && Math.abs(last.to - from) < NEXT_TO) {
      Object.assign(last, { to, bays: last.bays + 1 }).corners.push(...corners);
    } else {
      rooms.push({ wall, from, to, bays: 1, corners, across });
    }
  }
  return rooms;
}

function furnish(glass, pattern) {
  const { position } = glass.attributes;
  const lamp = new Float32Array(position.count * 3);
  const inside = new Float32Array(position.count * 3);
  // Not Math.random: the same rooms are lit after a restart.
  let state = 7919 * (pattern + 1);
  const next = () => (state = (state * 16807) % 2147483647) / 2147483647;
  for (const { corners, across, from, to } of roomsOf(glass)) {
    const power = next() < LIT_SHARE ? LAMP_POWER : 0;
    const color = LAMPS[Math.floor(next() * LAMPS.length)].map(c => c * power);
    const heights = corners.map(i => position.getY(i));
    const low = Math.min(...heights);
    const high = Math.max(...heights);
    for (const i of corners) {
      lamp.set(color, i * 3);
      inside.set([(across(i) - from) / (to - from), (position.getY(i) - low) / (high - low), to - from], i * 3);
    }
  }
  glass.setAttribute("lamp", new THREE.BufferAttribute(lamp, 3));
  glass.setAttribute("room", new THREE.BufferAttribute(inside, 3));
  return glass;
}

const kits = new Map();
const stacks = new Map();

const walled = name => [name, `${name}-glass`];
const SHAPES = {
  default: [...walled("base"), ...walled("floor-0"), ...walled("floor-1"), "roof"],
  startup: [...walled("base"), ...walled("floor-0"), ...walled("floor-1"), ...walled("crown")],
  client: [...walled("base"), ...walled("floor-0"), ...walled("floor-1"), "roof"],
  side: [...walled("base"), "rafters", "roof"],
  research: [...walled("base"), "ribs", "dome"],
  portfolio: [...walled("base"), "deck", "roof"],
  props: ["tree", "tree-fine", "crate"],
  alarm: ["base", "base-fine", "lens", "mirror"],
  party: ["podium", "trophy", "hat", "cannon", "brass", "stand", "balloon"],
};

// Refuses an incomplete file: better the plain building than half of this one.
export function useKit(type, shapes) {
  const whole = shape => shape?.index && ["position", "normal", "color"].every(name => shape.attributes[name]);
  const missing = SHAPES[type].filter(name => !whole(shapes.get(name)));
  if (missing.length) throw new Error(`${type}.glb has no ${missing}`);
  kits.set(type, shapes);
  for (const key of stacks.keys()) if (key.startsWith(`${type}|`)) stacks.delete(key);
}

export const kitShape = (type, name) => kits.get(type)?.get(name);
export const hasKit = type => kits.has(type);

const asked = new Map();

// Asked for when the first building of its type is put up: most worlds have two
// or three of the six. After a failure, the next building put up asks again.
// `onChange` is for whoever asks first; the promise is kept either way.
export function loadKit(type, onChange) {
  if (!asked.has(type)) {
    asked.set(type, loadModel(type).then(shapes => useKit(type, shapes)).then(onChange, error => {
      asked.delete(type);
      console.warn(`Rafiq World: plain ${type}.`, error);
    }));
  }
  return asked.get(type);
}

// `storeys` is [name, height it stands at] from the ground up.
export function stack(type, storeys, pattern) {
  const shapes = kits.get(type);
  const key = `${type}|${storeys.map(([name]) => name)}`;
  const pile = suffix => {
    const pieces = storeys.map(([name, y]) => ({ geometry: shapes.get(name + suffix), y })).filter(piece => piece.geometry);
    return pieces.length ? share(mergeShapes(pieces)) : null;
  };
  if (!stacks.has(key)) stacks.set(key, { solid: pile(""), fine: pile("-fine"), glass: new Map() });
  const made = stacks.get(key);
  if (!made.glass.has(pattern)) {
    made.glass.set(pattern, furnish(pile("-glass"), pattern));
  }
  return { solid: made.solid, fine: made.fine, glass: made.glass.get(pattern) };
}
