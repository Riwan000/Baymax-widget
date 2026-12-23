// The island and everything standing on it.
import * as THREE from "./three.module.js";
import { createBuilding } from "./building.js";
import { createCrates } from "./crates.js";
import { COLUMN_GAP, FACING, ROW_GAP, slotPlace, worldRadius } from "./layout.js";
import { STATE } from "./palette.js";
import { diffWorld, isActive } from "./state.js";
import { createWorkers } from "./workers.js";

const NIGHT = 0x061a14;
const MAX_BEACONS = 512;
const LIGHT_EASE = 3;
// Between the front of one row of yards and the backs of the next.
const STREET = { z: 7 };
// The corners of the area where sessions without a project stand.
const PLAZA = { reach: 4.2, height: 2.6 };
const WINDOW_LIGHT = { active: 1.5, idle: 0.35, offline: 0.03 };

const flat = (geometry, color, y) => {
  const mesh = new THREE.Mesh(geometry, new THREE.MeshStandardMaterial({ color, roughness: 0.95 }));
  mesh.rotation.x = -Math.PI / 2;
  mesh.position.y = y;
  mesh.receiveShadow = true;
  return mesh;
};

export function createScene(renderer) {
  const scene = new THREE.Scene();
  scene.background = new THREE.Color(NIGHT);
  scene.add(new THREE.HemisphereLight(0xb9f2de, 0x143527, 1.9));
  const sun = new THREE.DirectionalLight(0xfff0d6, 2.6);
  sun.castShadow = true;
  sun.shadow.mapSize.set(2048, 2048);
  sun.shadow.normalBias = 0.05;
  scene.add(sun, sun.target);
  const rim = new THREE.DirectionalLight(0x2ee6a6, 0.7);
  rim.position.set(-12, 8, -14);
  scene.add(rim);

  // Buildings stand still, so shadows are redrawn only when one changes.
  renderer.shadowMap.enabled = true;
  renderer.shadowMap.type = THREE.PCFShadowMap;
  renderer.shadowMap.autoUpdate = false;

  const beacons = new THREE.InstancedMesh(
    new THREE.SphereGeometry(0.2, 12, 8), new THREE.MeshBasicMaterial(), MAX_BEACONS,
  );
  beacons.count = 0;
  beacons.frustumCulled = false;
  scene.add(beacons);

  const buildings = new Map();
  const workers = createWorkers(scene);
  const crates = createCrates(scene);
  // Sessions with no project stand on the plaza and need a label there.
  const plaza = { label: new THREE.Vector3(0, 3.6, 0) };
  let gathering = null;
  let projects = new Map();
  let island = null;
  let radius = 0;

  function layIsland(nextRadius) {
    if (island) {
      island.traverse(node => {
        node.geometry?.dispose();
        node.material?.dispose();
      });
      island.removeFromParent();
    }
    radius = nextRadius;
    island = new THREE.Group();
    const ground = new THREE.Mesh(
      new THREE.CylinderGeometry(radius, radius + 0.8, 1.6, 96),
      new THREE.MeshStandardMaterial({ color: 0x0c2a20, roughness: 1 }),
    );
    ground.position.y = -0.8;
    ground.receiveShadow = true;
    island.add(ground, flat(new THREE.CircleGeometry(4.4, 48), 0x123b2d, 0.02));
    const edge = flat(new THREE.RingGeometry(4.4, 4.55, 64), 0x2ee6a6, 0.03);
    edge.material.emissive.set(0x2ee6a6);
    edge.material.emissiveIntensity = 0.5;
    island.add(edge);
    // Streets between the blocks, each as long as the island is wide there.
    const streets = new THREE.Group();
    streets.rotation.y = FACING;
    const street = (offset, width, alongX) => {
      const length = 2 * Math.sqrt(Math.max(0, (radius - 1) ** 2 - offset ** 2));
      if (!length) return;
      const strip = flat(new THREE.PlaneGeometry(alongX ? length : width, alongX ? width : length), 0x143a2d, alongX ? 0.012 : 0.01);
      strip.position[alongX ? "z" : "x"] = offset;
      streets.add(strip);
    };
    const blocks = Math.ceil(radius / COLUMN_GAP);
    for (let i = -blocks; i <= blocks; i++) {
      street(i * ROW_GAP + STREET.z, 1.7, true);
      street(i * COLUMN_GAP + COLUMN_GAP / 2, 0.8, false);
    }
    island.add(streets);
    scene.add(island);

    const reach = radius + 6;
    Object.assign(sun.shadow.camera, { left: -reach, right: reach, top: reach, bottom: -reach, near: 1, far: reach * 4 });
    sun.shadow.camera.updateProjectionMatrix();
    sun.position.set(reach * 0.7, reach * 1.3, reach * 0.8);
  }
  layIsland(worldRadius([]));

  function place(project) {
    buildings.get(project.id)?.dispose();
    const building = createBuilding(project, slotPlace(project.slot));
    building.light = 0;
    buildings.set(project.id, building);
    scene.add(building.group);
  }

  // Returns true when what has to be in view changed, so the view needs framing again.
  function apply(model) {
    const change = diffWorld(projects, model);
    workers.sync(model.projects, { arrived: projects.size === 0 });
    const hadGathering = Boolean(gathering);
    gathering = model.projects.find(p => p.slot === null && p.sessions.length) ?? null;
    projects = change.next;
    for (const id of change.removed) {
      buildings.get(id).dispose();
      buildings.delete(id);
    }
    for (const project of [...change.added, ...change.reshaped]) place(project);
    const rebuilt = change.added.length + change.removed.length + change.reshaped.length > 0;
    const restacked = crates.sync(projects);
    if (rebuilt || restacked) renderer.shadowMap.needsUpdate = true;
    const next = worldRadius([...projects.values()].map(p => p.slot));
    if (next !== radius) layIsland(next);
    return rebuilt || hadGathering !== Boolean(gathering);
  }

  // The corners of every plot, for the camera to keep in view.
  function landmarks() {
    const points = [];
    for (const { bounds } of buildings.values()) {
      for (const x of [bounds.min.x, bounds.max.x]) {
        for (const z of [bounds.min.z, bounds.max.z]) {
          points.push(new THREE.Vector3(x, bounds.min.y, z), new THREE.Vector3(x, bounds.max.y, z));
        }
      }
    }
    if (gathering) {
      for (const x of [-PLAZA.reach, PLAZA.reach]) {
        for (const z of [-PLAZA.reach, PLAZA.reach]) {
          points.push(new THREE.Vector3(x, 0, z), new THREE.Vector3(x, PLAZA.height, z));
        }
      }
    }
    return points;
  }

  const matrix = new THREE.Matrix4();
  const color = new THREE.Color();
  const still = new THREE.Quaternion();
  const size = new THREE.Vector3();

  // Returns true while something still has to move.
  function animate(time, dt, calm) {
    let busy = workers.animate(dt, calm);
    const drops = crates.animate(dt, calm);
    if (drops.busy) busy = true;
    if (drops.landed) renderer.shadowMap.needsUpdate = true;
    let index = 0;
    for (const [id, project] of projects) {
      const building = buildings.get(id);
      const active = isActive(project);
      const goal = active ? WINDOW_LIGHT.active : project.state === "offline" ? WINDOW_LIGHT.offline : WINDOW_LIGHT.idle;
      building.light += (goal - building.light) * (1 - Math.exp(-LIGHT_EASE * dt));
      if (Math.abs(goal - building.light) > 0.01) busy = true;
      building.setLight(building.light);
      building.move(time, dt, active && !calm);
      if (active && !calm) busy = true;

      const blocked = project.state === "permission";
      const pulse = calm || !active ? 0.5 : 0.5 + 0.5 * Math.sin(time * (blocked ? 9 : 2.5));
      const scale = blocked ? 1.7 + pulse * 0.9 : active ? 1 + pulse * 0.25 : 0.7;
      color.set(STATE[project.state].color);
      if (!active) color.multiplyScalar(0.45);
      else if (blocked) color.multiplyScalar(0.7 + pulse * 0.9);
      if (index < MAX_BEACONS) {
        beacons.setMatrixAt(index, matrix.compose(building.beacon, still, size.setScalar(scale)));
        beacons.setColorAt(index, color);
        index += 1;
      }
    }
    beacons.count = index;
    beacons.instanceMatrix.needsUpdate = true;
    if (beacons.instanceColor) beacons.instanceColor.needsUpdate = true;
    return busy;
  }

  const raycaster = new THREE.Raycaster();
  const hit = new THREE.Vector3();
  function pick(pointer, camera) {
    raycaster.setFromCamera(pointer, camera);
    let nearest = null;
    let best = Infinity;
    for (const [id, building] of buildings) {
      if (!raycaster.ray.intersectBox(building.bounds, hit)) continue;
      const distance = hit.distanceTo(raycaster.ray.origin);
      if (distance < best) [nearest, best] = [id, distance];
    }
    return nearest;
  }

  // Everything that carries a label: [project, where it stands].
  function labelled() {
    const all = [...projects.values()].map(project => [project, buildings.get(project.id).label]);
    return gathering ? [...all, [gathering, plaza.label]] : all;
  }

  return {
    scene, buildings, workers, crates, labelled, apply, landmarks, animate, pick,
    get projects() { return projects; },
    get radius() { return radius; },
  };
}
