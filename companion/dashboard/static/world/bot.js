// The worker: the taskbar companion at work. His body is in rafiq.js, his screen
// in faces.js; here are his poses and what he holds.
//
// The tool shows only in his colour, so he stays the same character everywhere;
// the panel names it. The state shows on his screen.
import * as THREE from "./three.module.js";
import { makeFaces } from "./faces.js";
import { kitShape } from "./kit.js";
import { STATE } from "./palette.js";
import { Parts, canvasTexture, solidMaterial } from "./parts.js";
import { JOINT, U, robotMaterial, shellFor } from "./rafiq.js";

const EASE = 9;
const SETTLED = 0.004;
// Heads tip back a little, towards a camera that looks down at them.
const LOOK_UP = -0.3;
// Fits between the sides of the dock, ears included.
const DOCKED_SCALE = 0.7;
const FACES_PER_SECOND = 2.5;
// On top of his head, a little to one side.
const HAT = { x: 1.6 * U, y: 12.6 * U, size: 0.5, tip: -0.14 };

let faces = null;
let snooze = null;
function makeSnooze() {
  const map = canvasTexture(128, 96, ctx => {
    ctx.fillStyle = "#d7f5e8";
    ctx.font = '800 72px "Segoe UI", sans-serif';
    ctx.fillText("z", 14, 84);
    ctx.font = '800 48px "Segoe UI", sans-serif';
    ctx.fillText("z", 66, 46);
  });
  return new THREE.SpriteMaterial({ map, transparent: true, depthWrite: false, toneMapped: false });
}

// --- Body --------------------------------------------------------------------

let props = null;
function makeProps() {
  const build = fill => {
    const parts = new Parts();
    fill(parts);
    return parts.merge();
  };
  return {
    hammer: build(parts => {
      parts.pole("#8a5a36", 0.45 * U, 8 * U, 0, 0, 2.6 * U, 6, [Math.PI / 2, 0, 0]);
      parts.box("#c3ccd2", 2.4 * U, 5 * U, 2.4 * U, 0, 0, 6.4 * U);
    }),
    crate: build(parts => {
      parts.box("#c89a5e", 6 * U, 5 * U, 5 * U, 0, 0, 0);
      parts.box("#8a5a36", 6.3 * U, 1 * U, 5.3 * U, 0, 0, 0);
    }),
    bench: build(parts => {
      parts.box("#9c7348", 1.25, 0.1, 0.55, 0, 0.5, 0);
      for (const side of [-0.5, 0.5]) parts.box("#5a3b26", 0.1, 0.46, 0.45, side, 0.23, 0);
      parts.box("#8c9ba3", 0.4, 0.14, 0.3, 0.3, 0.6, 0);
    }),
    // The widget's recharge bay with the front and top left open, so a resting
    // worker can still be seen from above.
    dock: build(parts => {
      parts.rounded("#0e3d2f", 1.44, 0.14, 1.05, 0.06, 0, 0.07, 0);
      parts.rounded("#0e3d2f", 1.44, 1.15, 0.14, 0.06, 0, 0.58, -0.46);
      for (const side of [-0.66, 0.66]) parts.rounded("#0e3d2f", 0.13, 0.85, 1.0, 0.06, side, 0.43, 0);
      parts.box("#00c885", 1.2, 0.06, 0.05, 0, 1.17, -0.46);
      parts.box("#00c885", 0.9, 0.05, 0.05, 0, 0.1, 0.53);
    }),
    ring: new THREE.RingGeometry(0.56, 0.66, 32).rotateX(-Math.PI / 2),
    shadow: new THREE.CircleGeometry(0.55, 24).rotateX(-Math.PI / 2),
    shadowMaterial: new THREE.MeshBasicMaterial({ color: 0x010805, transparent: true, opacity: 0.45, depthWrite: false }),
    alarm: new THREE.MeshBasicMaterial({ color: STATE.permission.color, toneMapped: false }),
  };
}

// Arms: `x` swings forward when negative, `z` lifts sideways, `bend` is the elbow.
const REST = {
  armLx: 0, armLz: -0.16, bendL: -0.24, armRx: 0, armRz: 0.16, bendR: -0.24, legs: 0,
  lean: 0, roll: 0, nod: LOOK_UP, tilt: 0, turn: 0, lift: 0, squash: 1, size: 1,
};

// Where every joint should be right now. `t` is the worker's own clock.
export function poseFor(state, t, { walking, docked, party = false }) {
  const swing = Math.sin(t * 9);
  if (party && !walking) {
    // Arms up by turns, on the beat of the hops.
    const beat = Math.sin(t * 6);
    const hop = Math.abs(beat);
    return {
      ...REST, armLx: -1.5 - beat * 0.7, armRx: -1.5 + beat * 0.7, armLz: -0.4, armRz: 0.4, bendL: -0.45, bendR: -0.45,
      legs: beat * 0.25, turn: Math.sin(t * 3) * 0.5, roll: beat * 0.1, tilt: -beat * 0.14, lift: hop * 0.26, squash: 0.94 + hop * 0.1,
      size: docked ? DOCKED_SCALE : 1,
    };
  }
  if (walking) {
    return {
      ...REST, armLx: swing * 0.5, armRx: -swing * 0.5, bendL: -0.35 + Math.min(0, swing) * 0.3,
      bendR: -0.35 - Math.max(0, swing) * 0.3, legs: swing * 0.45, lean: 0.08, roll: swing * 0.05,
      tilt: -swing * 0.04, lift: Math.abs(swing) * 0.04,
    };
  }
  if (docked) return { ...REST, size: DOCKED_SCALE, squash: 0.95, nod: 0.12, armLz: -0.08, armRz: 0.08, bendL: -0.1, bendR: -0.1, lift: 0.14 };
  switch (state) {
    case "running": {
      // Slow up, fast down: an even swing looks like waving. Out to the side,
      // because the hammer must not cover his screen.
      const beat = (t * 1.7) % 1;
      const raised = beat < 0.65 ? beat / 0.65 : 1 - (beat - 0.65) / 0.35;
      return {
        ...REST, armRx: -0.92 - raised * 0.55, armRz: raised * 0.35, bendR: -0.95 - raised * 0.4, armLx: -0.8, bendL: -1.1,
        lean: 0.12 - raised * 0.1, nod: LOOK_UP + 0.14 - raised * 0.14,
      };
    }
    case "thinking":
      // One hand up at his chin.
      return {
        ...REST, tilt: Math.sin(t * 1.3) * 0.06,
        armRx: -1.35, armRz: -0.3, bendR: -1.15,
      };
    case "editing": {
      const side = Math.sin(t * 2.2);
      return {
        ...REST, armLx: -0.95, armRx: -0.95, bendL: -0.9, bendR: -0.9, armLz: 0.05, armRz: -0.05,
        turn: side * 0.45, nod: LOOK_UP + 0.1, lift: Math.abs(Math.cos(t * 2.2)) * 0.05,
      };
    }
    case "permission": {
      // Hands up in front of him: beside his head they would be hidden by it.
      const wave = Math.sin(t * 8) * 0.25;
      return { ...REST, armLx: -1.5, armRx: -1.5, armLz: -0.4 + wave, armRz: 0.4 + wave, bendL: -0.75, bendR: -0.75, lift: Math.abs(Math.sin(t * 5)) * 0.2 };
    }
    case "done": {
      const hop = Math.abs(Math.sin(t * 4));
      return { ...REST, armLx: -1.4, armRx: -1.4, armLz: -0.45, armRz: 0.45, bendL: -0.5 - hop * 0.3, bendR: -0.5 - hop * 0.3, lift: hop * 0.3, squash: 0.93 + hop * 0.12 };
    }
    default:
      return REST;
  }
}

// He is only asleep in his dock; on his way there his eyes are open.
const faceOf = (state, docked) => (docked ? "asleep" : state === "idle" ? "running" : state);

export function createBot(hostId) {
  props ??= makeProps();
  faces ??= makeFaces();
  snooze ??= makeSnooze();
  const group = new THREE.Group();
  const figure = new THREE.Group();
  const mesh = (parent, geometry, material = solidMaterial) => {
    const made = new THREE.Mesh(geometry, material);
    parent.add(made);
    return made;
  };
  const shell = shellFor(hostId, false);
  // Left is a mirrored right: `side` flips the shape, not the pose.
  const joint = (parent, name, side = 1) => {
    const made = mesh(parent, shell[name], robotMaterial);
    const [x, y] = JOINT[name] ?? [0, 0];
    made.position.set(x * U * side, y * U, 0);
    made.scale.x = side;
    return [name, made];
  };
  const body = joint(figure, "body");
  const head = joint(figure, "head");
  const armL = joint(figure, "arm", -1);
  const armR = joint(figure, "arm");
  const foreL = joint(armL[1], "fore");
  const foreR = joint(armR[1], "fore");
  const legL = joint(figure, "leg", -1);
  const legR = joint(figure, "leg");
  const joints = [body, head, armL, armR, foreL, foreR, legL, legR];
  const screen = mesh(head[1], shell.screen, faces.running[0]);
  const hammer = mesh(foreR[1], props.hammer);
  hammer.position.y = -4.9 * U;
  // Tipped over his fist, so it lands flat while his hand stays above the bench.
  hammer.rotation.x = 1.1;
  const crate = mesh(figure, props.crate);
  crate.position.set(0, 11 * U, 9 * U);
  const hat = new THREE.Mesh(undefined, solidMaterial);
  hat.position.set(HAT.x, HAT.y, 0);
  hat.rotation.z = HAT.tip;
  hat.scale.setScalar(HAT.size);
  hat.visible = false;
  head[1].add(hat);
  const shadow = mesh(group, props.shadow, props.shadowMaterial);
  shadow.position.y = 0.035;
  const ring = mesh(group, props.ring, shell.ring);
  ring.position.y = 0.045;
  const sleep = new THREE.Sprite(snooze);
  sleep.scale.set(0.75, 0.56, 1);
  sleep.position.set(0.55, 1.85, 0);
  group.add(figure, sleep);

  let now = { ...REST };

  // Returns true while any joint is still on its way somewhere.
  function update(state, time, dt, { walking, docked, calm, party = false }) {
    const look = shellFor(hostId, state === "stale");
    for (const [name, made] of joints) made.geometry = look[name];
    screen.geometry = look.screen;
    ring.material = state === "permission" ? props.alarm : look.ring;
    const frames = party ? faces.running : faces[faceOf(state, docked)] ?? faces.stale;
    screen.material = frames[calm ? 0 : Math.floor(time * FACES_PER_SECOND) % frames.length];
    hammer.visible = state === "running" && !walking && !party;
    crate.visible = state === "editing" && !walking && !party;
    sleep.visible = docked && !party;
    // Its shape is only loaded for the first celebration.
    hat.geometry = kitShape("party", "hat") ?? hat.geometry;
    hat.visible = party && hat.geometry.index !== null;

    const goal = poseFor(state, calm ? 0.4 : time, { walking, docked, party: party && !calm });
    // Swings follow their curve exactly; easing them would shrink them.
    const step = calm ? 1 : 1 - Math.exp(-EASE * dt);
    let unsettled = false;
    const next = {};
    for (const key of Object.keys(REST)) {
      next[key] = now[key] + (goal[key] - now[key]) * step;
      if (Math.abs(goal[key] - next[key]) > SETTLED) unsettled = true;
    }
    now = next;
    armL[1].rotation.set(now.armLx, 0, now.armLz);
    armR[1].rotation.set(now.armRx, 0, now.armRz);
    foreL[1].rotation.x = now.bendL;
    foreR[1].rotation.x = now.bendR;
    legL[1].rotation.x = -now.legs;
    legR[1].rotation.x = now.legs;
    figure.rotation.set(now.lean, now.turn, now.roll);
    figure.position.y = now.lift;
    figure.scale.set(now.size / Math.sqrt(now.squash), now.size * now.squash, now.size / Math.sqrt(now.squash));
    head[1].rotation.set(now.nod, 0, now.tilt);
    return unsettled;
  }

  return { group, update };
}

export function createProp(kind) {
  props ??= makeProps();
  const mesh = new THREE.Mesh(props[kind], solidMaterial);
  mesh.receiveShadow = true;
  return mesh;
}
