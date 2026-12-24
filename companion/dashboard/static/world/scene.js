// The island and everything standing on it.
import * as THREE from "./three.module.js";
import { createAlarms } from "./alarm.js";
import { createBuilding } from "./building.js";
import { TYPES } from "./building-types.js";
import { createCrates } from "./crates.js";
import { createIsland } from "./island.js";
import { loadKit, setAir } from "./kit.js";
import { FACING, slotPlace, worldRadius } from "./layout.js";
import { createMeadow } from "./meadow.js";
import { STATE } from "./palette.js";
import { createParty } from "./party.js";
import { loadRafiq } from "./rafiq.js";
import { createSky } from "./sky.js";
import { diffWorld, isActive } from "./state.js";
import { createWorkers } from "./workers.js";

const MAX_BEACONS = 512;
const LIGHT_EASE = 3;
const HAS_WALLS = 7;
const HAS_TREES = 9;
const kitOf = type => (type in TYPES ? type : "default");
// The corners of the area where sessions without a project stand.
const PLAZA = { reach: 4.2, height: 2.6 };
// Its alarm stands on the ground, behind the robots.
const PLAZA_ALARM = { behind: 2.6, y: 0.12 };
// Room for the alarm between a roof and the name over it.
const ALARM_ROOM = 1.7;
// In island radii, seen from the default camera: left, right, back, and the rock
// in front.
const SHORE = [[-0.92, 0, 0.56], [0.92, 0, -0.56], [-0.52, 0, -0.85], [0.52, -0.42, 0.85]];
const RIM_LIGHT = 0.7;
const RIM_COLOR = 0x2ee6a6;
// How much fireworks light up the island: at night a lot, by day hardly.
const BURST_LIGHT = { night: 1.1, day: 0.3 };
// The sun moves a quarter of a degree a minute. Shadows are the dearest thing
// here to draw, so they follow it in steps nobody will notice.
const SHADOW_HOURS = 0.05;
// Physics in longer steps than this would let crates and robots overshoot.
const LONGEST_STEP = 0.1;
const WINDOW_LIGHT = { active: 1.5, idle: 0.35, offline: 0.03 };

// `onChange` runs when something that was still loading has arrived.
// `onParty` gets each project as its celebration begins.
export function createScene(renderer, onChange, onParty) {
  const scene = new THREE.Scene();
  const sky = createSky(scene);
  // The night's green edge light. By day the sun would drown it anyway.
  const rim = new THREE.DirectionalLight(RIM_COLOR, RIM_LIGHT);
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
  const party = createParty(scene, onChange, onParty);
  const alarms = createAlarms(scene, () => {
    ringAlarms();
    onChange();
  });
  loadRafiq(onChange);
  const crates = createCrates(scene);
  // Those already standing were built plain, before the shapes were here.
  const rebuild = concerns => {
    for (const project of projects.values()) if (concerns(project)) place(project);
    renderer.shadowMap.needsUpdate = true;
    onChange();
  };
  loadKit("props", () => {
    crates.refresh();
    rebuild(project => project.stage.id === HAS_TREES);
  });
  // Sessions with no project stand on the plaza and need a label there.
  const plaza = { label: new THREE.Vector3(0, 3.6, 0) };
  let gathering = null;
  let projects = new Map();
  const island = createIsland(scene, () => {
    renderer.shadowMap.needsUpdate = true;
    onChange();
  });
  const meadow = createMeadow(scene);
  let planted = "";
  let shadowTime = null;
  let isDay = true;
  let radius = 0;

  function layIsland(nextRadius) {
    radius = nextRadius;
    island.resize(radius);
    sky.fit(radius);
    renderer.shadowMap.needsUpdate = true;
  }
  layIsland(worldRadius([]));

  // Grass keeps off the plots in use, so it is replanted when those change.
  function plant() {
    const slots = [...projects.values()].map(p => p.slot).filter(slot => slot !== null).sort((a, b) => a - b);
    const wanted = `${radius}:${slots}`;
    if (wanted === planted) return;
    planted = wanted;
    meadow.plant(radius, slots);
  }

  function place(project) {
    const before = buildings.get(project.id);
    const type = kitOf(project.type);
    if (project.stage.id >= HAS_WALLS) loadKit(type, () => rebuild(other => kitOf(other.type) === type && other.stage.id >= HAS_WALLS));
    const building = createBuilding(project, slotPlace(project.slot));
    // Only now, so that a building that can't be made leaves the old one standing.
    before?.dispose();
    building.light = before?.light ?? 0;
    buildings.set(project.id, building);
    scene.add(building.group);
  }

  const isBlocked = project => project.state === "permission";

  function ringAlarms() {
    const places = new Map();
    for (const [id, project] of projects) {
      const { beacon, center } = buildings.get(id);
      if (isBlocked(project)) places.set(id, { light: beacon, ground: center });
    }
    if (gathering && isBlocked(gathering)) {
      const { behind, y } = PLAZA_ALARM;
      places.set(gathering.id, {
        light: { x: -Math.sin(FACING) * behind, y, z: -Math.cos(FACING) * behind }, ground: { x: 0, z: 0 },
      });
    }
    alarms.sync(places);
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
    ringAlarms();
    const restacked = crates.sync(projects);
    if (rebuilt || restacked) renderer.shadowMap.needsUpdate = true;
    const next = worldRadius([...projects.values()].map(p => p.slot));
    if (next !== radius) layIsland(next);
    plant();
    return rebuilt || hadGathering !== Boolean(gathering);
  }

  // Fireworks borrow the edge light. One of their own would make every material
  // on the island be compiled again, and that stops the picture for a moment.
  function lightRim() {
    const { power, color: burst } = party.glow();
    const own = isDay ? 0 : RIM_LIGHT;
    const extra = power * (isDay ? BURST_LIGHT.day : BURST_LIGHT.night);
    rim.intensity = own + extra;
    rim.color.set(RIM_COLOR).lerp(burst, extra / Math.max(own + extra, 0.001));
  }

  // Costs next to nothing, so it may be called on every poll.
  function setTime(hours) {
    const now = sky.setTime(hours);
    setAir(now);
    isDay = now.isDay;
    party.setDay(isDay);
    lightRim();
    if (shadowTime !== null && Math.abs(hours - shadowTime) < SHADOW_HOURS) return;
    shadowTime = hours;
    renderer.shadowMap.needsUpdate = true;
  }

  function setEco(on) {
    sky.setEco(on);
    meadow.setVisible(!on);
    renderer.shadowMap.needsUpdate = true;
  }

  // What the camera keeps in view: the corners of every plot, and enough of the
  // shore and the rock below it to see that the island floats.
  function landmarks() {
    const points = SHORE.map(([x, y, z]) => new THREE.Vector3(x, y, z).multiplyScalar(radius));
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
  function animate(time, dt, calm, distance) {
    let busy = false;
    for (let left = dt; left > 0; left -= LONGEST_STEP) {
      const step = Math.min(left, LONGEST_STEP);
      const drops = crates.animate(step, calm);
      busy = workers.animate(step, calm) || drops.busy;
      if (drops.landed) renderer.shadowMap.needsUpdate = true;
    }
    if (party.animate(dt)) busy = true;
    lightRim();
    workers.dance(party.guests());
    alarms.animate(time, calm, distance);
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

      // Those have an alarm there instead.
      if (isBlocked(project)) continue;
      const pulse = calm || !active ? 0.5 : 0.5 + 0.5 * Math.sin(time * 2.5);
      const scale = active ? 1 + pulse * 0.25 : 0.7;
      color.set(STATE[project.state].color);
      if (!active) color.multiplyScalar(0.45);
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
    const all = [...projects.values()].map(project => {
      const { label } = buildings.get(project.id);
      return [project, isBlocked(project) ? label.clone().setY(label.y + ALARM_ROOM) : label];
    });
    return gathering ? [...all, [gathering, plaza.label]] : all;
  }

  function celebrate(project, calm) {
    const building = buildings.get(project.id);
    if (!building) return null;
    const { center, bounds } = building;
    return party.celebrate({ project, place: new THREE.Vector3(center.x, 0, center.z), height: bounds.max.y, calm });
  }

  // A handful of confetti over the robot that has finished.
  function applaud(sessionId, calm) {
    const spot = workers.whereIs(sessionId);
    if (spot && !calm) party.puff(spot);
  }

  return {
    scene, buildings, workers, crates, alarms, celebrate, applaud, isPartying: party.isOn, labelled, apply, landmarks, animate, pick, setTime, setEco,
    drift: sky.drift,
    get projects() { return projects; },
    get radius() { return radius; },
  };
}
