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
