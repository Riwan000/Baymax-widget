// Mesh building blocks shared by the buildings and the workers.
import * as THREE from "./three.module.js";

export const solidMaterial = new THREE.MeshStandardMaterial({ vertexColors: true, roughness: 0.75 });

const ROUND_SEGMENTS = 4;

// Three.js ships this as an add-on, but add-ons import the bare name "three",
// which needs an import map, which the page's CSP blocks.
export function roundedBox(width, height, depth, radius) {
  const n = ROUND_SEGMENTS * 2 + 1;
  const geometry = new THREE.BoxGeometry(1, 1, 1, n, n, n);
  const { position, normal } = geometry.attributes;
  const inner = new THREE.Vector3(width / 2 - radius, height / 2 - radius, depth / 2 - radius);
  const corner = new THREE.Vector3();
  const out = new THREE.Vector3();
  for (let i = 0; i < position.count; i++) {
    out.fromBufferAttribute(position, i);
    // The middle strip of each face spans the flat part, the rest the corner.
    const pull = axis => {
      const step = Math.round((out[axis] + 0.5) * n);
      const side = step <= ROUND_SEGMENTS ? -1 : 1;
      corner[axis] = side * inner[axis];
      const along = side < 0 ? (ROUND_SEGMENTS - step) / ROUND_SEGMENTS : (step - ROUND_SEGMENTS - 1) / ROUND_SEGMENTS;
      out[axis] = side * Math.tan((along * Math.PI) / 4);
    };
    pull("x");
    pull("y");
    pull("z");
    out.normalize();
    normal.setXYZ(i, out.x, out.y, out.z);
    position.setXYZ(i, corner.x + out.x * radius, corner.y + out.y * radius, corner.z + out.z * radius);
  }
  return geometry;
}

export class Parts {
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

  // One made in Blender, which has its own colours and stays everyone's.
  shape(geometry, x, y, z, scale, turn) {
    const flat = geometry.toNonIndexed().applyMatrix4(new THREE.Matrix4().makeRotationY(turn).scale(new THREE.Vector3(scale, scale, scale)));
    this.items.push({ geometry: flat.translate(x, y, z), color: null });
  }

  box(color, w, h, d, x, y, z, rotation) {
    this.add(new THREE.BoxGeometry(w, h, d), color, x, y, z, rotation);
  }

  rounded(color, w, h, d, radius, x, y, z) {
    this.add(roundedBox(w, h, d, radius), color, x, y, z);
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
      const { position: p, normal: n, color: own } = item.geometry.attributes;
      position.set(p.array, at * 3);
      normal.set(n.array, at * 3);
      for (let i = 0; i < p.count; i++) {
        if (item.color) item.color.toArray(color, (at + i) * 3);
        else for (let axis = 0; axis < 3; axis++) color[(at + i) * 3 + axis] = own.getComponent(i, axis);
      }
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

const AS_IT_IS = [1, 1, 1];

// One indexed geometry from shapes made in Blender, which bring their own
// colours. `tint` multiplies those, `y` lifts a shape, `scale` is for them all.
export function mergeShapes(pieces, scale = 1) {
  const count = pieces.reduce((sum, { geometry }) => sum + geometry.attributes.position.count, 0);
  const position = new Float32Array(count * 3);
  const normal = new Float32Array(count * 3);
  const color = new Float32Array(count * 3);
  const index = [];
  let at = 0;
  for (const { geometry: { attributes, index: order }, tint = AS_IT_IS, y = 0 } of pieces) {
    const own = attributes.position.count;
    for (let i = 0; i < own; i++) {
      for (let axis = 0; axis < 3; axis++) {
        const to = (at + i) * 3 + axis;
        position[to] = (attributes.position.getComponent(i, axis) + (axis === 1 ? y : 0)) * scale;
        normal[to] = attributes.normal.getComponent(i, axis);
        color[to] = attributes.color.getComponent(i, axis) * tint[axis];
      }
    }
    const corners = order ? order.count : own;
    for (let i = 0; i < corners; i++) index.push(at + (order ? order.getX(i) : i));
    at += own;
  }
  const whole = new THREE.BufferGeometry();
  whole.setAttribute("position", new THREE.BufferAttribute(position, 3));
  whole.setAttribute("normal", new THREE.BufferAttribute(normal, 3));
  whole.setAttribute("color", new THREE.BufferAttribute(color, 3));
  whole.setIndex(index);
  return whole;
}

export function canvasTexture(width, height, draw) {
  const canvas = document.createElement("canvas");
  canvas.width = width;
  canvas.height = height;
  draw(canvas.getContext("2d"), width, height);
  const texture = new THREE.CanvasTexture(canvas);
  texture.colorSpace = THREE.SRGBColorSpace;
  texture.anisotropy = 4;
  return texture;
}
