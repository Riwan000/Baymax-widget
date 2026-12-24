// Keeps one robot per live session and moves them about.
import * as THREE from "./three.module.js";
import { createBot, createProp } from "./bot.js";
import {
  DOCK_Z, DOOR, SPOT_X, SPOT_Z, assignSpots, createWalker, goTo, homeOf,
  isAt, isHeadingFor, isWalking, walk,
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
  let partying = new Set();

  function placePlot(plot, project) {
    // Sessions without a project gather on the plaza, centred on their spots.
    const place = project.slot === null
      ? { x: -Math.sin(FACING) * (SPOT_Z - 0.6), z: -Math.cos(FACING) * (SPOT_Z - 0.6) }
      : slotPlace(project.slot);
    plot.position.set(place.x, 0, place.z);
    plot.rotation.y = FACING;
    plot.updateMatrixWorld(true);
  }

  function setSpot(worker, spot) {
    worker.spot = spot;
    worker.dock.position.set(SPOT_X[spot], 0, DOCK_Z);
    worker.bench.position.set(SPOT_X[spot], 0, SPOT_Z + 0.75);
  }

  const isResting = worker => worker.session.state === "idle";
  const homeFor = worker => homeOf(worker.spot, { leaving: worker.leaving, resting: isResting(worker) });

  function addWorker(crew, session, spot, arrived) {
    const worker = {
      bot: createBot(session.host), dock: createProp("dock"), bench: createProp("bench"),
      session, leaving: false, size: arrived ? 1 : 0, heading: 0,
      walker: createWalker(DOOR.x, DOOR.z), clock: spot * 1.7, sparks: 0,
    };
    setSpot(worker, spot);
    worker.bench.scale.setScalar(0.001);
    worker.dock.scale.setScalar(arrived && isResting(worker) ? 1 : 0.001);
    if (arrived) Object.assign(worker.walker, homeFor(worker));
    crew.plot.add(worker.bot.group, worker.dock, worker.bench);
    crew.workers.set(session.id, worker);
  }

  function dismiss(worker) {
    worker.leaving = true;
    // Its last state is over: a red face walking off would be a false alarm.
    worker.session = { ...worker.session, state: "idle" };
  }

  function forget(crew, id) {
    const { bot, dock, bench } = crew.workers.get(id);
    // Their meshes and materials are shared by every worker, so none are freed.
    crew.plot.remove(bot.group, dock, bench);
    crew.workers.delete(id);
  }

  function crewOf(project) {
    if (!crews.has(project.id)) {
      const plot = new THREE.Group();
      scene.add(plot);
      crews.set(project.id, { plot, workers: new Map(), spots: new Map(), hidden: 0, mover: null });
    }
    return crews.get(project.id);
  }

  // `arrived` puts everyone straight in place: on first load nobody has just
  // started, and a crowd pouring out of every door would say they had.
  function sync(projects, { arrived }) {
    const present = new Set();
    for (const project of projects) {
      if (!project.sessions.length && !crews.has(project.id)) continue;
      present.add(project.id);
      const crew = crewOf(project);
      placePlot(crew.plot, project);
      const { spots, hidden } = assignSpots(crew.spots, project.sessions);
      crew.spots = spots;
      crew.hidden = hidden;
      const sessions = new Map(project.sessions.map(s => [s.id, s]));
      for (const [id, worker] of crew.workers) {
        if (!spots.has(id)) dismiss(worker);
      }
      for (const [id, spot] of spots) {
        const worker = crew.workers.get(id);
        if (!worker) {
          addWorker(crew, sessions.get(id), spot, arrived);
          continue;
        }
        // Also turns round one that was on its way out.
        worker.leaving = false;
        worker.session = sessions.get(id);
        if (worker.spot !== spot) setSpot(worker, spot);
      }
    }
    // The project itself is gone; its workers still get to walk off.
    for (const [id, crew] of crews) {
      if (present.has(id)) continue;
      crew.spots = new Map();
      crew.hidden = 0;
      for (const worker of crew.workers.values()) dismiss(worker);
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

  // Whoever stands in the column a worker is assigned to, on their way out or
  // to another spot.
  const occupantOf = (crew, worker) => [...crew.workers.values()].find(other =>
    other !== worker && !isAt(other.walker, DOOR) && Math.abs(other.walker.x - SPOT_X[worker.spot]) < 1);

  // Lower goes first. One waiting for approval must not queue behind the rest,
  // and neither must whoever is standing in its spot.
  function urgency(worker, blockedSpots) {
    if (worker.session.state === "permission" || (worker.leaving && blockedSpots.has(worker.spot))) return 0;
    if (worker.leaving) return 1;
    // Not on show yet, so before those that only change places.
    return isAt(worker.walker, DOOR) ? 2 : 3;
  }

  // One worker of a building moves at a time: the aisle is one robot wide.
  function direct(crew) {
    const isFree = worker => worker.leaving || !occupantOf(crew, worker);
    const mover = crew.workers.get(crew.mover);
    if (mover) {
      // Its spot can change under way, to one that isn't free yet. Then it
      // waits inside.
      const goal = isFree(mover) ? homeFor(mover) : DOOR;
      if (!isAt(mover.walker, goal)) {
        if (!isHeadingFor(mover.walker, goal)) goTo(mover.walker, goal);
        return;
      }
    }
    const waiting = [...crew.workers].filter(([, worker]) => !isAt(worker.walker, homeFor(worker)));
    const blockedSpots = new Set(
      waiting.filter(([, w]) => w.session.state === "permission").map(([, w]) => w.spot));
    const ready = waiting.filter(([, worker]) => isFree(worker));
    // Two that must swap places are never free; one of them steps inside.
    const [id, worker] = (ready.length ? ready : waiting)
      .sort(([, a], [, b]) => urgency(a, blockedSpots) - urgency(b, blockedSpots))[0] ?? [null, null];
    crew.mover = id;
    if (worker) goTo(worker.walker, isFree(worker) ? homeFor(worker) : DOOR);
  }

  // Whoever waits for the user, or has stopped answering, is no part of it.
  const isDancing = (projectId, { session, leaving }) =>
    partying.has(projectId) && !leaving && session.state !== "permission" && session.state !== "stale";

  function moveWorker(crew, id, worker, dt, calm, party) {
    const { walker, session, bot } = worker;
    if (calm) Object.assign(walker, { ...homeFor(worker), vx: 0, vz: 0, path: [] });
    walk(walker, dt);
    const walking = isWalking(walker);
    const outside = !isAt(walker, DOOR);
    worker.size = calm ? Number(outside) : approach(worker.size, Number(outside), GROW_RATE * dt);
    if (worker.leaving && worker.size <= 0) {
      forget(crew, id);
      return true;
    }

    // Workers face the camera side, where their screens can be read.
    const wanted = walking && Math.hypot(walker.vx, walker.vz) > 0.2 ? Math.atan2(walker.vx, walker.vz) : 0;
    const turn = Math.atan2(Math.sin(wanted - worker.heading), Math.cos(wanted - worker.heading));
    worker.heading = calm ? 0 : worker.heading + approach(0, turn, TURN_RATE * dt);

    worker.clock += dt;
    const resting = isResting(worker) && !worker.leaving;
    const docked = resting && isAt(walker, homeFor(worker));
    bot.group.position.set(walker.x, 0, walker.z);
    bot.group.rotation.y = worker.heading;
    bot.group.scale.setScalar(Math.max(worker.size, 0.001));
    const posing = bot.update(session.state, worker.clock, dt, { walking, docked, calm, party });

    let growing = false;
    const show = (prop, shown) => {
      const goal = shown ? 1 : 0.001;
      const scale = calm ? goal : approach(prop.scale.x, goal, GROW_RATE * dt);
      if (scale !== goal) growing = true;
      prop.scale.setScalar(scale);
      prop.visible = scale > 0.01;
    };
    show(worker.dock, resting && outside);
    const atWork = !worker.leaving && !resting && isAt(walker, homeFor(worker));
    show(worker.bench, BENCH_STATES.has(session.state) && atWork && !party);

    const active = ACTIVE_STATES.has(session.state);
    if (session.state === "running" && atWork && !calm && !party) {
      worker.sparks += dt * SPARKS_PER_SECOND;
      // Only as the hammer lands, which is the last third of each swing.
      if ((worker.clock * 1.7) % 1 > 0.9 && worker.sparks >= 1) {
        emit(crew, worker);
        worker.sparks = Math.min(worker.sparks - 1, 4);
      }
    }
    return walking || posing || growing || worker.size !== Number(outside) || Math.abs(turn) > 0.01 || (active && !calm);
  }

  // Returns true while something still has to move. Resting workers don't
  // count, so a quiet world costs nothing.
  function animate(dt, calm) {
    let busy = false;
    for (const [projectId, crew] of [...crews]) {
      if (!calm) direct(crew);
      for (const [id, worker] of [...crew.workers]) {
        if (moveWorker(crew, id, worker, dt, calm, isDancing(projectId, worker))) busy = true;
      }
      if (!crew.workers.size) {
        scene.remove(crew.plot);
        crews.delete(projectId);
      }
    }
    return moveSparks(dt) || busy;
  }

  // Where each worker's face is, as a low and a high point, for the labels.
  // For one on its way that is where it is going, or labels would dodge it
  // step by step.
  function heads() {
    const all = [];
    for (const { plot, workers } of crews.values()) {
      for (const worker of workers.values()) {
        if (worker.leaving) continue;
        const home = homeFor(worker);
        const at = y => new THREE.Vector3(home.x, y, home.z).applyMatrix4(plot.matrixWorld);
        // A label over a blocked worker hides the one thing that must be seen.
        const weight = worker.session.state === "permission" ? 10 : 1;
        all.push({ low: at(0.7), high: at(2), weight });
      }
    }
    return all;
  }

  // Where a session's robot stands, or null when it is not on show.
  function whereIs(sessionId) {
    for (const { plot, workers } of crews.values()) {
      const walker = workers.get(sessionId)?.walker;
      if (walker) return new THREE.Vector3(walker.x, 0, walker.z).applyMatrix4(plot.matrixWorld);
    }
    return null;
  }

  return {
    sync, animate, heads, whereIs,
    // The projects whose robots dance.
    dance(ids) {
      partying = ids;
    },
    hiddenAt: id => crews.get(id)?.hidden ?? 0,
    count: () => [...crews.values()].reduce((sum, crew) => sum + [...crew.workers.values()].filter(w => !w.leaving).length, 0),
  };
}
