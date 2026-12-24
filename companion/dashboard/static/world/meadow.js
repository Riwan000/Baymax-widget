// The blades of grass: one instanced mesh, so one draw call however many.
import * as THREE from "./three.module.js";
import { FACING, slotPlace } from "./layout.js";
import { pathDistance } from "./ground.js";

const PER_AREA = 4.5;
const MOST = 12000;
const BLADES = 6;
const PLAZA = 4.9;
// Half the size of a project's yard. Grass would grow through its floor.
const PLOT = { x: 4, z: 5.7 };
// Beyond the paths' ragged edge.
const VERGE = 0.3;

// Seeded, so the same grass is there after a reload.
function randomFrom(seed) {
  let state = seed;
  return () => {
    state = (state * 1664525 + 1013904223) >>> 0;
    return state / 4294967296;
  };
}

// 0 to 1, in soft patches: grass grows in clumps, not evenly.
const clump = (x, z) =>
  0.5 + 0.25 * Math.sin(x * 0.61 + 1.7 * Math.sin(z * 0.37)) + 0.25 * Math.sin(z * 0.83 + 1.3 * Math.sin(x * 0.29 + 2));

const isInPlot = (x, z, plot) => {
  const dx = x - plot.x;
  const dz = z - plot.z;
  return Math.abs(dx * Math.cos(FACING) - dz * Math.sin(FACING)) < PLOT.x
    && Math.abs(dx * Math.sin(FACING) + dz * Math.cos(FACING)) < PLOT.z;
};

// Where grass grows on the flat land, as [x, z, size].
export function grassSpots(radius, slots) {
  const plots = slots.map(slotPlace);
  const random = randomFrom(7);
  const spots = [];
  const tries = Math.min(MOST, Math.round(Math.PI * radius ** 2 * PER_AREA));
  for (let i = 0; i < tries; i++) {
    const away = Math.sqrt(random()) * radius;
    const angle = random() * Math.PI * 2;
    const [chance, size] = [random(), random()];
    const x = Math.cos(angle) * away;
    const z = Math.sin(angle) * away;
    const thick = clump(x, z);
    if (away < PLAZA || chance > 0.2 + thick || pathDistance(x, z) < VERGE) continue;
    if (plots.some(plot => isInPlot(x, z, plot))) continue;
    spots.push([x, z, 0.6 + 0.35 * thick + 0.45 * size]);
  }
  return spots;
}

// One tuft: thin triangles leaning outward, dark at the root.
function tuftGeometry() {
  const random = randomFrom(3);
  const position = [];
  const color = [];
  for (let i = 0; i < BLADES; i++) {
    const angle = (i + random() * 0.7) / BLADES * Math.PI * 2;
    const [out, side] = [[Math.cos(angle), Math.sin(angle)], [-Math.sin(angle), Math.cos(angle)]];
    const tall = 0.2 + random() * 0.18;
    const lean = 0.06 + random() * 0.14;
    for (const sign of [-1, 1]) {
      position.push(out[0] * 0.04 + side[0] * 0.034 * sign, -0.02, out[1] * 0.04 + side[1] * 0.034 * sign);
      color.push(0.62, 0.66, 0.6);
    }
    position.push(out[0] * lean, tall, out[1] * lean);
    color.push(1.35, 1.3, 1.1);
  }
  const geometry = new THREE.BufferGeometry();
  geometry.setAttribute("position", new THREE.Float32BufferAttribute(position, 3));
  geometry.setAttribute("color", new THREE.Float32BufferAttribute(color, 3));
  // Lit like the ground it stands on. By their own sides, half the blades would
  // be black and the lawn would look dirty.
  geometry.setAttribute("normal", new THREE.Float32BufferAttribute(position.map((_, i) => i % 3 === 1 ? 1 : 0), 3));
  return geometry;
}

export function createMeadow(scene) {
  const geometry = tuftGeometry();
  const material = new THREE.MeshLambertMaterial({ vertexColors: true, side: THREE.DoubleSide });
  material.onBeforeCompile = shader => {
    // Three.js turns the normal round on a back face, which is the same darkness again.
    shader.fragmentShader = shader.fragmentShader
      .replace("#include <normal_fragment_begin>", "vec3 normal = normalize(vNormal);\nvec3 nonPerturbedNormal = normal;");
  };
  let mesh = null;
  let isVisible = true;

  function plant(radius, slots) {
    if (mesh) {
      mesh.removeFromParent();
      mesh.dispose();
    }
    const spots = grassSpots(radius, slots);
    const random = randomFrom(11);
    mesh = new THREE.InstancedMesh(geometry, material, spots.length);
    const at = new THREE.Object3D();
    const color = new THREE.Color();
    spots.forEach(([x, z, size], i) => {
      at.position.set(x, 0, z);
      at.rotation.y = random() * Math.PI * 2;
      at.scale.set(size * 1.25, size, size * 1.25);
      at.updateMatrix();
      mesh.setMatrixAt(i, at.matrix);
      const dry = random() ** 3;
      mesh.setColorAt(i, color.setRGB(0.115 + 0.1 * dry, 0.2 + 0.04 * dry, 0.042 + 0.02 * dry, THREE.LinearSRGBColorSpace));
    });
    mesh.receiveShadow = true;
    mesh.visible = isVisible;
    scene.add(mesh);
  }

  function setVisible(next) {
    isVisible = next;
    if (mesh) mesh.visible = next;
  }

  return { plant, setVisible };
}
