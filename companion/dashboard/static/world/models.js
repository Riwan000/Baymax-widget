// Loads the .glb shapes that tools/world3d builds in Blender.
//
// Not Three.js's own GLTFLoader: it imports the bare name "three", which needs
// an import map, which the page's CSP blocks, and it is far more than plain
// shapes with vertex colours need.
import * as THREE from "./three.module.js";

const MAGIC = 0x46546c67;
const HEADER = 12;
const CHUNK_HEADER = 8;
const ARRAYS = { 5121: Uint8Array, 5123: Uint16Array, 5125: Uint32Array, 5126: Float32Array };
const WIDTHS = { SCALAR: 1, VEC2: 2, VEC3: 3, VEC4: 4 };
const NAMES = { POSITION: "position", NORMAL: "normal", COLOR_0: "color" };

// Returns Map(mesh name -> BufferGeometry).
export function parseGlb(buffer) {
  const view = new DataView(buffer);
  if (view.getUint32(0, true) !== MAGIC) throw new Error("not a .glb file");
  const jsonLength = view.getUint32(HEADER, true);
  const json = JSON.parse(new TextDecoder().decode(new Uint8Array(buffer, HEADER + CHUNK_HEADER, jsonLength)));
  const start = HEADER + CHUNK_HEADER + jsonLength + CHUNK_HEADER;

  function attribute(index) {
    const { bufferView, byteOffset = 0, componentType, count, type, normalized = false } = json.accessors[index];
    const slice = json.bufferViews[bufferView];
    if (slice.byteStride) throw new Error("interleaved .glb files are not supported");
    const from = start + (slice.byteOffset ?? 0) + byteOffset;
    const array = ARRAYS[componentType];
    const length = count * WIDTHS[type];
    // A slice past the end is just shorter, and would draw as a shape with holes.
    if (from + length * array.BYTES_PER_ELEMENT > buffer.byteLength) throw new Error("the .glb file is cut short");
    // Copied, so the rest of the file can be freed.
    const data = new array(buffer.slice(from, from + length * array.BYTES_PER_ELEMENT));
    return new THREE.BufferAttribute(data, WIDTHS[type], normalized);
  }

  return new Map(json.meshes.map(({ name, primitives: [{ attributes, indices }] }) => {
    const geometry = new THREE.BufferGeometry();
    for (const [key, index] of Object.entries(attributes)) {
      if (NAMES[key]) geometry.setAttribute(NAMES[key], attribute(index));
    }
    geometry.setIndex(attribute(indices));
    return [name, geometry];
  }));
}

const loading = new Map();

// Each file is read once. A failed one is forgotten, so it can be tried again.
export function loadModel(name) {
  if (!loading.has(name)) {
    const request = fetch(`/world/${name}.glb`)
      .then(response => {
        if (!response.ok) throw new Error(`${name}.glb: ${response.status}`);
        return response.arrayBuffer();
      })
      .then(parseGlb);
    request.catch(() => loading.delete(name));
    loading.set(name, request);
  }
  return loading.get(name);
}
