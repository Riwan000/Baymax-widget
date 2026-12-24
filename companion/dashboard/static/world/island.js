// The floating island: its shape from Blender, and the paths laid on it.
import * as THREE from "./three.module.js";
import { COLUMN_GAP, FACING, ROW_GAP } from "./layout.js";
import { loadModel } from "./models.js";

// Radius of the flat middle in each file, as in tools/world3d/build_island.py.
const SIZES = [["small", 24], ["medium", 42], ["large", 66]];
// Between the front of one row of yards and the backs of the next.
const STREET_Z = 7;
const PATH = 0x9a8763;
const PAVING = 0xa9a08a;
const ACCENT = 0x2ee6a6;
// [angle, distance and height in island radii, size, which islet]
const ISLETS = [
  [2.5, 1.75, -0.18, 0.2, 0], [4.95, 2.0, 0.04, 0.13, 1], [4.4, 1.7, -0.34, 0.16, 2],
  [1.5, 1.9, -0.42, 0.15, 1], [5.5, 1.95, -0.6, 0.2, 0], [0.4, 1.65, -0.7, 0.11, 2],
];

// Fine grain for vertex colours, worked out per pixel instead of stored in a
// texture. It fades with distance, where it would only shimmer.
function groundMaterial(scale, strength, roughness, look = { vertexColors: true }) {
  const material = new THREE.MeshStandardMaterial({ ...look, roughness });
  material.onBeforeCompile = shader => {
    shader.vertexShader = shader.vertexShader
      .replace("#include <common>", "#include <common>\nvarying vec3 vGround;")
      .replace("#include <begin_vertex>", "#include <begin_vertex>\nvGround = (modelMatrix * vec4(position, 1.0)).xyz;");
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <common>", `#include <common>
        varying vec3 vGround;
        float grainAt(vec3 p) { return fract(sin(dot(floor(p), vec3(12.9898, 78.233, 37.719))) * 43758.5453); }
        float grain(vec3 p) {
          vec3 f = fract(p); f = f * f * (3.0 - 2.0 * f);
          vec2 e = vec2(1.0, 0.0);
          return mix(
            mix(mix(grainAt(p), grainAt(p + e.xyy), f.x), mix(grainAt(p + e.yxy), grainAt(p + e.xxy), f.x), f.y),
            mix(mix(grainAt(p + e.yyx), grainAt(p + e.xyx), f.x), mix(grainAt(p + e.yxx), grainAt(p + e.xxx), f.x), f.y), f.z);
        }`)
      .replace("#include <color_fragment>", `#include <color_fragment>
        float fine = clamp(1.4 - length(vViewPosition) / 90.0, 0.0, 1.0);
        float rough = grain(vGround * ${scale.toFixed(2)}) * 0.6 + grain(vGround * ${(scale * 3.7).toFixed(2)}) * 0.4 * fine + 0.2 * (1.0 - fine);
        diffuseColor.rgb *= 1.0 + (rough - 0.5) * ${strength.toFixed(2)};`);
  };
  material.customProgramCacheKey = () => `ground-${scale}-${strength}`;
  return material;
}

const flat = (geometry, color, y) => {
  const mesh = new THREE.Mesh(geometry, groundMaterial(3.1, 0.45, 0.95, { color }));
  mesh.rotation.x = -Math.PI / 2;
  mesh.position.y = y;
  mesh.receiveShadow = true;
  return mesh;
};

function layPaths(radius) {
  const paths = new THREE.Group();
  paths.add(flat(new THREE.CircleGeometry(4.4, 48), PAVING, 0.03));
  const edge = flat(new THREE.RingGeometry(4.4, 4.55, 64), ACCENT, 0.035);
  edge.material.emissive.set(ACCENT);
  edge.material.emissiveIntensity = 0.5;
  paths.add(edge);
  // Between the blocks, each as long as the island is wide there.
  const streets = new THREE.Group();
  streets.rotation.y = FACING;
  const street = (offset, width, alongX) => {
    const length = 2 * Math.sqrt(Math.max(0, (radius - 1) ** 2 - offset ** 2));
    if (!length) return;
    const strip = flat(new THREE.PlaneGeometry(alongX ? length : width, alongX ? width : length), PATH, alongX ? 0.022 : 0.016);
    strip.position[alongX ? "z" : "x"] = offset;
    streets.add(strip);
  };
  const blocks = Math.ceil(radius / COLUMN_GAP);
  for (let i = -blocks; i <= blocks; i++) {
    street(i * ROW_GAP + STREET_Z, 1.7, true);
    street(i * COLUMN_GAP + COLUMN_GAP / 2, 0.8, false);
  }
  paths.add(streets);
  return paths;
}

const free = group => {
  group.traverse(node => {
    node.geometry?.dispose();
    node.material?.dispose();
  });
  group.removeFromParent();
};

// `onChange` runs when a shape has arrived and the picture is out of date.
export function createIsland(scene, onChange) {
  const turf = groundMaterial(2.6, 0.55, 1);
  const stone = groundMaterial(1.1, 0.5, 0.95);
  let paths = null;
  let plain = null;
  let land = null;
  let landName = "";
  let radius = 0;

  function showPlain() {
    if (plain) free(plain);
    plain = new THREE.Mesh(
      new THREE.CylinderGeometry(radius, radius * 0.7, radius * 0.35, 64),
      new THREE.MeshStandardMaterial({ color: 0x4d7a2c, roughness: 1 }),
    );
    plain.position.y = -radius * 0.175;
    plain.receiveShadow = true;
    scene.add(plain);
  }

  function showLand(name, flatRadius, shapes) {
    // Only the one in use stays in graphics memory; its data is kept, so
    // showing it again is just an upload.
    land?.traverse(node => node.geometry?.dispose());
    land?.removeFromParent();
    if (plain) free(plain);
    plain = null;
    land = new THREE.Group();
    for (const [part, geometry] of shapes) {
      const mesh = new THREE.Mesh(geometry, part.endsWith("grass") ? turf : stone);
      mesh.receiveShadow = true;
      land.add(mesh);
    }
    landName = name;
    land.scale.setScalar(radius / flatRadius);
    scene.add(land);
  }

  const islets = new THREE.Group();
  scene.add(islets);
  loadModel("islets").then(shapes => {
    for (const [angle, away, height, size, kind] of ISLETS) {
      const mesh = new THREE.Mesh(shapes.get(`islet-${kind}`), stone);
      mesh.position.set(Math.sin(angle) * away, height, Math.cos(angle) * away);
      mesh.rotation.y = angle * 2;
      mesh.scale.setScalar(size);
      islets.add(mesh);
    }
    onChange();
  }).catch(error => console.warn("Rafiq World: no islets.", error));

  function resize(next) {
    radius = next;
    if (paths) free(paths);
    paths = layPaths(radius);
    scene.add(paths);
    islets.scale.setScalar(radius);
    const [name, flatRadius] = SIZES.find(([, size]) => size >= radius) ?? SIZES.at(-1);
    if (name === landName) {
      land.scale.setScalar(radius / flatRadius);
      return;
    }
    if (!land) showPlain();
    else land.scale.setScalar(radius / SIZES.find(([size]) => size === landName)[1]);
    // The plain island stays if the shape can't be loaded.
    loadModel(`island-${name}`).then(shapes => {
      const wanted = SIZES.find(([, size]) => size >= radius) ?? SIZES.at(-1);
      if (wanted[0] !== name) return;
      showLand(name, flatRadius, shapes);
      onChange();
    }).catch(error => console.warn("Rafiq World: plain island.", error));
  }

  return { resize };
}
