// The robots' body: the taskbar companion, built light in Blender by
// tools/world3d/build_rafiq.py and painted here in the colour of the tool.
import * as THREE from "./three.module.js";
import { loadModel } from "./models.js";
import { HOSTS } from "./palette.js";
import { Parts, mergeShapes } from "./parts.js";

// One of the character's units, in world units. Two side by side at a plot
// stand 1.75 apart, and he is 24.5 of these wide over the ears, with room to sway.
export const U = 0.066;
// Where each joint turns, from the joint it hangs on; as PIVOTS in the script.
export const JOINT = {
  head: [0, 13.4], arm: [5.2, 11], fore: [1, -2.6], leg: [2.6, 5.5],
};
const SCREEN = { width: 24 * 0.61, height: 16 * 0.61, middle: 19.8 - 13.4 };
const STALE_SHELL = "#77827d";

export const robotMaterial = new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.36 });

// Plain stand-ins with the same joints. Whoever needs approval must be seen
// even when the file can't be loaded.
const PLAIN = {
  head: parts => parts.rounded("#ffffff", 21, 13.4, 13, 3.8, 0, 6.5, 0),
  body: parts => parts.rounded("#ffffff", 8.8, 7.5, 6.8, 2.7, 0, 9, 0),
  arm: parts => parts.rounded("#ffffff", 2.8, 3.6, 2.8, 1.3, 1, -0.8, 0),
  fore: parts => parts.rounded("#ffffff", 2.8, 6, 2.8, 1.3, 0, -2.8, 0),
  leg: parts => parts.rounded("#808080", 4, 5, 5.4, 1.3, 0, -3, 0.6),
};

function plainShapes() {
  const shapes = new Map(Object.entries(PLAIN).map(([joint, fill]) => {
    const parts = new Parts();
    fill(parts);
    return [`${joint}-shell`, parts.merge()];
  }));
  return shapes.set("screen", new THREE.PlaneGeometry(SCREEN.width, SCREEN.height).translate(0, SCREEN.middle, 6.6));
}

// The glass, with the picture laid on it from the front.
function screenOf(shape) {
  const glass = shape.clone().scale(U, U, U);
  const { position } = shape.attributes;
  const uv = new Float32Array(position.count * 2);
  for (let i = 0; i < position.count; i++) {
    uv[i * 2] = position.getX(i) / SCREEN.width + 0.5;
    uv[i * 2 + 1] = (position.getY(i) - SCREEN.middle) / SCREEN.height + 0.5;
  }
  return glass.setAttribute("uv", new THREE.BufferAttribute(uv, 2));
}

const JOINTS = ["head", "body", "arm", "fore", "leg"];

export function paintShell(shapes, hostId, grey) {
  const color = grey ? STALE_SHELL : (HOSTS[hostId] ?? HOSTS.unknown).color;
  const tint = new THREE.Color(color).toArray();
  const shell = { ring: new THREE.MeshBasicMaterial({ color, toneMapped: false }) };
  for (const joint of JOINTS) {
    // The plain stand-ins have no fixed parts.
    const fixed = shapes.get(`${joint}-fixed`);
    shell[joint] = mergeShapes([
      { geometry: shapes.get(`${joint}-shell`), tint }, ...(fixed ? [{ geometry: fixed }] : []),
    ], U);
  }
  return shell;
}

let shapes = null;
let screen = null;
const shells = new Map();

// Refuses an incomplete set before anything is given up for it.
export function useShapes(next) {
  const missing = [...JOINTS.map(joint => `${joint}-shell`), "screen"].filter(name => !next.has(name));
  if (missing.length) throw new Error(`rafiq.glb has no ${missing}`);
  const glass = screenOf(next.get("screen"));
  for (const shell of shells.values()) {
    for (const part of Object.values(shell)) part.dispose();
  }
  shells.clear();
  screen?.dispose();
  shapes = next;
  screen = glass;
}

// Shared by every robot, and replaced when the real shape arrives, so ask again
// on every update instead of keeping one.
export function shellFor(hostId, grey) {
  if (!shapes) useShapes(plainShapes());
  const key = `${hostId}|${grey}`;
  if (!shells.has(key)) shells.set(key, { ...paintShell(shapes, hostId, grey), screen });
  return shells.get(key);
}

// `onChange` runs when his shape has arrived and the picture is out of date.
export function loadRafiq(onChange) {
  loadModel("rafiq").then(next => {
    useShapes(next);
    onChange();
  }).catch(error => console.warn("Rafiq World: plain robots.", error));
}
