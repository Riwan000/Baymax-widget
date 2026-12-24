// The floating island: its shape from Blender, and the plaza laid on it.
import * as THREE from "./three.module.js";
import { pavingMaterial, scrubMaterial, stoneMaterial, turfMaterial } from "./ground.js";
import { loadModel } from "./models.js";

// Radius of the flat middle in each file, as in tools/world3d/build_island.py.
const SIZES = [["small", 24], ["medium", 42], ["large", 66]];
const ACCENT = 0x2ee6a6;
// [angle, distance and height in island radii, size, which islet]
const ISLETS = [
  [2.5, 1.75, -0.18, 0.2, 0], [4.95, 2.0, 0.04, 0.13, 1], [4.4, 1.7, -0.34, 0.16, 2],
  [1.5, 1.9, -0.42, 0.15, 1], [5.5, 1.95, -0.6, 0.2, 0], [0.4, 1.65, -0.7, 0.11, 2],
];

function layPlaza() {
  const plaza = new THREE.Group();
  const flat = (geometry, material, y) => {
    const mesh = new THREE.Mesh(geometry.rotateX(-Math.PI / 2), material);
    mesh.position.y = y;
    mesh.receiveShadow = true;
    plaza.add(mesh);
  };
  flat(new THREE.CircleGeometry(4.4, 48), pavingMaterial(), 0.03);
  flat(new THREE.RingGeometry(4.4, 4.55, 64),
    new THREE.MeshStandardMaterial({ color: ACCENT, emissive: ACCENT, emissiveIntensity: 0.5 }), 0.035);
  return plaza;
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
  const landRadius = { value: 0 };
  const turf = turfMaterial(landRadius);
  const stone = stoneMaterial();
  const scrub = scrubMaterial();
  const materials = { grass: turf, rock: stone, shore: scrub };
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
      const mesh = new THREE.Mesh(geometry, materials[part.split("-").at(-1)]);
      mesh.receiveShadow = true;
      land.add(mesh);
    }
    landName = name;
    land.scale.setScalar(radius / flatRadius);
    scene.add(land);
  }

  scene.add(layPlaza());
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
    landRadius.value = radius;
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
