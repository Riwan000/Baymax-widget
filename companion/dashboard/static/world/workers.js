// Keeps one robot per live session and moves them about.
import * as THREE from "./three.module.js";
import { createBot, createProp } from "./bot.js";
import {
  DOCK_Z, DOOR, SPOT_X, SPOT_Z, assignSpots, createWalker, goTo, isWalking,
  routeIn, routeOut, routeToDock, routeToWork, walk,
} from "./crew.js";
import { FACING, slotPlace } from "./layout.js";
import { ACTIVE_STATES } from "./state.js";

const TURN_RATE = 9;
const GROW_RATE = 5;
const BENCH_STATES = new Set(["running", "editing"]);
const MAX_SPARKS = 90;
const SPARK_LIFE = 0.45;
const SPARKS_PER_SECOND = 14;
const GRAVITY = 7;

const approach = (from, to, step) => (Math.abs(to - from) <= step ? to : from + Math.sign(to - from) * step);

export function createWorkers(scene) {
  const crews = new Map();

  function placePlot(plot, project) {
    // Sessions without a project gather on the plaza, centred on their spots.
    const place = project.slot === null
      ? { x: -Math.sin(FACING) * (SPOT_Z - 0.6), z: -Math.cos(FACING) * (SPOT_Z - 0.6) }
      : slotPlace(project.slot);
    plot.position.set(place.x, 0, place.z);
    plot.rotation.y = FACING;
    plot.updateMatrixWorld(true);
  }

  function addWorker(crew, session, spot, arrived) {
    const bot = createBot(session.host);
    const dock = createProp("dock");
    const bench = createProp("bench");
    dock.position.set(SPOT_X[spot], 0, DOCK_Z);
    bench.position.set(SPOT_X[spot], 0, SPOT_Z + 0.75);
    dock.scale.setScalar(0.001);
    bench.scale.setScalar(0.001);
    crew.plot.add(bot.group, dock, bench);
    const worker = {
      bot, dock, bench, spot, session, leaving: false, size: arrived ? 1 : 0.001, heading: 0,
      walker: createWalker(DOOR.x, DOOR.z), clock: spot * 1.7, sparks: 0,
    };
    crew.workers.set(session.id, worker);
    const resting = session.state === "idle";
    if (arrived) {
      const end = (resting ? routeToDock : routeToWork)(spot).at(-1);
      Object.assign(worker.walker, { x: end.x, z: end.z });
      dock.scale.setScalar(resting ? 1 : 0.001);
    } else {
      goTo(worker.walker, [...routeIn(spot).slice(0, 2), ...(resting ? routeToDock : routeToWork)(spot)]);
    }
  }

  function dismiss(worker) {
    if (worker.leaving) return;
    worker.leaving = true;
    goTo(worker.walker, routeOut(worker.spot));
  }

  function forget(crew, id) {
    const { bot, dock, bench } = crew.workers.get(id);
    // Their meshes and materials are shared by every worker, so none are freed.
    crew.plot.remove(bot.group, dock, bench);
    crew.workers.delete(id);
  }

  // `arrived` puts everyone straight in place: on first load nobody has just
  // started, and a crowd pouring out of every door would say they had.
  function sync(projects, { arrived }) {
    const present = new Set();
    for (const project of projects) {
      if (!project.sessions.length && !crews.has(project.id)) continue;
      present.add(project.id);
      if (!crews.has(project.id)) {
        const plot = new THREE.Group();
        scene.add(plot);
        crews.set(project.id, { plot, workers: new Map(), spots: new Map(), hidden: 0 });
      }
      const crew = crews.get(project.id);
      placePlot(crew.plot, project);
      const { spots, hidden } = assignSpots(crew.spots, project.sessions);
      crew.spots = spots;
      crew.hidden = hidden;
      const sessions = new Map(project.sessions.map(s => [s.id, s]));
      for (const [id, worker] of crew.workers) {
        if (!spots.has(id)) dismiss(worker);
        // Back before it reached the door: replaced by a newcomer below.
        else if (worker.leaving) forget(crew, id);
      }
      for (const [id, spot] of spots) {
        const session = sessions.get(id);
        const worker = crew.workers.get(id);
        if (!worker) {
          addWorker(crew, session, spot, arrived);
          continue;
        }
        const rests = session.state === "idle";
        if (rests !== (worker.session.state === "idle")) {
          goTo(worker.walker, (rests ? routeToDock : routeToWork)(spot));
        }
        worker.session = session;
      }
    }
    for (const [id, crew] of crews) {
      if (present.has(id)) continue;
      scene.remove(crew.plot);
      crews.delete(id);
    }
  }

  // --- Sparks ---

  const sparkMesh = new THREE.InstancedMesh(
    new THREE.BoxGeometry(0.07, 0.07, 0.07),
    new THREE.MeshBasicMaterial({ color: 0xffd166, toneMapped: false }), MAX_SPARKS,
  );
  sparkMesh.frustumCulled = false;
  sparkMesh.count = 0;
  scene.add(sparkMesh);
  let sparks = [];
  const matrix = new THREE.Matrix4();
  const point = new THREE.Vector3();

  function emit(crew, worker) {
    if (sparks.length >= MAX_SPARKS) return;
    point.set(SPOT_X[worker.spot] + 0.3, 0.72, SPOT_Z + 0.75).applyMatrix4(crew.plot.matrixWorld);
    const spread = () => (Math.random() - 0.5) * 2.4;
    sparks.push({ x: point.x, y: point.y, z: point.z, vx: spread(), vy: 1.4 + Math.random() * 1.6, vz: spread(), age: 0 });
  }

  function moveSparks(dt) {
    for (const spark of sparks) {
      spark.age += dt;
      spark.vy -= GRAVITY * dt;
      spark.x += spark.vx * dt;
      spark.y += spark.vy * dt;
      spark.z += spark.vz * dt;
    }
    sparks = sparks.filter(spark => spark.age < SPARK_LIFE && spark.y > 0);
    sparks.forEach((spark, i) => sparkMesh.setMatrixAt(i, matrix.makeTranslation(spark.x, spark.y, spark.z)));
    sparkMesh.count = sparks.length;
    sparkMesh.instanceMatrix.needsUpdate = true;
    return sparks.length > 0;
  }

  // --- Every frame ---

  function moveWorker(crew, id, worker, dt, calm) {
    const { walker, session, bot } = worker;
    if (calm && isWalking(walker)) {
      const end = walker.path.at(-1);
      Object.assign(walker, { x: end.x, z: end.z, vx: 0, vz: 0, path: [] });
    }
    const others = [...crew.workers.values()].filter(other => other !== worker).map(other => other.walker);
    walk(walker, others, dt);
    const walking = isWalking(walker);
    const gone = worker.leaving && !walking;
    worker.size = calm ? (gone ? 0 : 1) : approach(worker.size, gone ? 0 : 1, GROW_RATE * dt);
    if (gone && worker.size <= 0) {
      forget(crew, id);
      return true;
    }

    // Workers face the camera side, where their screens can be read.
    const wanted = walking && Math.hypot(walker.vx, walker.vz) > 0.2 ? Math.atan2(walker.vx, walker.vz) : 0;
    const turn = Math.atan2(Math.sin(wanted - worker.heading), Math.cos(wanted - worker.heading));
    worker.heading = calm ? 0 : worker.heading + approach(0, turn, TURN_RATE * dt);

    worker.clock += dt;
    const resting = session.state === "idle";
    const docked = resting && !walking && !worker.leaving;
    bot.group.position.set(walker.x, 0, walker.z);
    bot.group.rotation.y = worker.heading;
    bot.group.scale.setScalar(Math.max(worker.size, 0.001));
    const posing = bot.update(session.state, worker.clock, dt, { walking, docked, calm });

    let growing = false;
    const show = (prop, shown) => {
      const goal = shown ? 1 : 0.001;
      const scale = calm ? goal : approach(prop.scale.x, goal, GROW_RATE * dt);
      if (scale !== goal) growing = true;
      prop.scale.setScalar(scale);
      prop.visible = scale > 0.01;
    };
    show(worker.dock, resting && !worker.leaving);
    show(worker.bench, BENCH_STATES.has(session.state) && !walking && !worker.leaving);

    const active = ACTIVE_STATES.has(session.state);
    if (session.state === "running" && !walking && !calm) {
      worker.sparks += dt * SPARKS_PER_SECOND;
      // Only as the hammer lands, which is the last third of each swing.
      if ((worker.clock * 1.7) % 1 > 0.9 && worker.sparks >= 1) {
        emit(crew, worker);
        worker.sparks = Math.min(worker.sparks - 1, 4);
      }
    }
    return walking || posing || growing || worker.size !== 1 || Math.abs(turn) > 0.01 || (active && !calm);
  }

  // Returns true while something still has to move. Resting workers don't
  // count, so a quiet world costs nothing.
  function animate(dt, calm) {
    let busy = false;
    for (const crew of crews.values()) {
      for (const [id, worker] of [...crew.workers]) {
        if (moveWorker(crew, id, worker, dt, calm)) busy = true;
      }
    }
    return moveSparks(dt) || busy;
  }

  // Where each worker's face is, as a low and a high point, for the labels.
  function heads() {
    const all = [];
    for (const { plot, workers } of crews.values()) {
      for (const { walker, session } of workers.values()) {
        const at = y => new THREE.Vector3(walker.x, y, walker.z).applyMatrix4(plot.matrixWorld);
        // A label over a blocked worker hides the one thing that must be seen.
        const weight = session.state === "permission" ? 10 : 1;
        all.push({ low: at(0.7), high: at(2), weight });
      }
    }
    return all;
  }

  return {
    sync, animate, heads,
    hiddenAt: id => crews.get(id)?.hidden ?? 0,
    count: () => [...crews.values()].reduce((sum, crew) => sum + [...crew.workers.values()].filter(w => !w.leaving).length, 0),
  };
}
