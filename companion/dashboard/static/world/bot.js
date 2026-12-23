// The worker: the widget's own screen-bot in 3D, with the same proportions as
// _draw_white_inflatable_rafiq in ui/avatar_window.py. U is one of its units.
//
// The host shows in three ways (shell colour, chest shape, headgear), so hosts
// can be told apart without colour. The state shows on the screen, as a shape
// as well as a colour, for the same reason.
import * as THREE from "./three.module.js";
import { HOSTS, STATE } from "./palette.js";
import { Parts, canvasTexture, solidMaterial } from "./parts.js";

const U = 0.075;
const HEAD_Y = 11.5 * U;
const HEAD_CENTER = 7.6 * U;
const SHOULDER = { x: 5 * U, y: 10.6 * U };
const EASE = 9;
const SETTLED = 0.004;
// Heads tip back a little, towards a camera that looks down at them.
const LOOK_UP = -0.3;
const DOCKED_SCALE = 0.72;
const GLASS = "#07130f";
const EYE = "#b8ff00";
const STALE_SHELL = "#77827d";
const FACE = { width: 192, height: 128 };

// --- Faces -------------------------------------------------------------------

function face(draw, background = GLASS) {
  const map = canvasTexture(FACE.width, FACE.height, (ctx, w, h) => {
    ctx.fillStyle = background;
    ctx.beginPath();
    ctx.roundRect(0, 0, w, h, 34);
    ctx.fill();
    ctx.lineCap = ctx.lineJoin = "round";
    ctx.textAlign = "center";
    ctx.textBaseline = "middle";
    draw(ctx);
  });
  return new THREE.MeshBasicMaterial({ map, transparent: true, toneMapped: false });
}

const bar = (ctx, color, x, y, w, h) => {
  ctx.fillStyle = color;
  ctx.beginPath();
  ctx.roundRect(x - w / 2, y - h / 2, w, h, Math.min(w, h) / 3);
  ctx.fill();
};

const symbol = (ctx, text, color) => {
  ctx.fillStyle = color;
  ctx.font = '900 118px "Segoe UI", sans-serif';
  ctx.fillText(text, FACE.width / 2, FACE.height / 2 + 6);
};

let faces = null;
function makeFaces() {
  const dots = lit => face(ctx => {
    for (const i of [0, 1, 2]) {
      ctx.globalAlpha = i === lit ? 1 : 0.4;
      ctx.fillStyle = STATE.thinking.color;
      ctx.beginPath();
      ctx.arc(48 + i * 48, i === lit ? 56 : 66, 17, 0, Math.PI * 2);
      ctx.fill();
    }
  });
  return {
    running: [face(ctx => { for (const x of [58, 134]) bar(ctx, EYE, x, 64, 34, 46); })],
    // Eyes down on the page, with a line of text and a cursor below them.
    editing: [face(ctx => {
      for (const x of [58, 134]) bar(ctx, STATE.editing.color, x, 44, 34, 18);
      bar(ctx, STATE.editing.color, 78, 92, 84, 12);
      bar(ctx, "#ffffff", 142, 88, 10, 38);
    })],
    thinking: [dots(0), dots(1), dots(2)],
    permission: [face(ctx => symbol(ctx, "!", "#ffffff"), STATE.permission.color)],
    done: [face(ctx => {
      ctx.strokeStyle = "#4dffb0";
      ctx.lineWidth = 20;
      ctx.beginPath();
      ctx.moveTo(56, 66);
      ctx.lineTo(84, 94);
      ctx.lineTo(138, 34);
      ctx.stroke();
    })],
    stale: [face(ctx => symbol(ctx, "?", "#a8b5b0"))],
    idle: [face(() => {})],
  };
}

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

const CHEST_SHAPE = {
  diamond: () => new THREE.CircleGeometry(2.3 * U, 4),
  hexagon: () => new THREE.CircleGeometry(2.1 * U, 6),
  triangle: () => new THREE.CircleGeometry(2.4 * U, 3).rotateZ(Math.PI / 2),
  square: () => new THREE.PlaneGeometry(3.4 * U, 3.4 * U),
  circle: () => new THREE.CircleGeometry(1.9 * U, 20),
};

const HEADGEAR = {
  antenna(parts, color) {
    parts.pole(color, 0.5 * U, 4.6 * U, 0, 17 * U, 0);
    parts.add(new THREE.IcosahedronGeometry(1.7 * U, 2), color, 0, 20 * U, 0);
  },
  fins(parts, color) {
    for (const side of [-1, 1]) {
      parts.rounded(color, 1.8 * U, 8.5 * U, 5 * U, 0.8 * U, side * 11.2 * U, 12.4 * U, 0);
    }
  },
  halo(parts, color) {
    parts.add(new THREE.TorusGeometry(5.4 * U, 0.8 * U, 8, 32), color, 0, 19 * U, 0, [Math.PI / 2, 0, 0]);
  },
  visor(parts, color) {
    parts.rounded(color, 20 * U, 2 * U, 4.6 * U, 0.9 * U, 0, 15 * U, 7 * U);
  },
  ribs(parts, color) {
    for (const x of [-4.4, 0, 4.4]) parts.rounded(color, 2 * U, 3 * U, 8 * U, 0.9 * U, x * U, 16 * U, 0);
  },
};

const shells = new Map();
function shellFor(hostId, grey) {
  const key = `${hostId}|${grey}`;
  if (shells.has(key)) return shells.get(key);
  const host = HOSTS[hostId] ?? HOSTS.unknown;
  const color = grey ? STALE_SHELL : host.color;
  const dark = new THREE.Color(color).multiplyScalar(0.55);
  const build = fill => {
    const parts = new Parts();
    fill(parts);
    return parts.merge();
  };
  const shell = {
    body: build(parts => {
      parts.rounded(color, 9.6 * U, 10 * U, 7 * U, 3 * U, 0, 8 * U, 0);
      if (host.glyph) parts.add(CHEST_SHAPE[host.glyph](), "#f4fff9", 0, 7.4 * U, 3.56 * U);
    }),
    head: build(parts => {
      parts.rounded(color, 21 * U, 15 * U, 11 * U, 4.6 * U, 0, HEAD_CENTER, 0);
      parts.rounded(dark, 18.6 * U, 12.8 * U, 1 * U, 0.45 * U, 0, HEAD_CENTER, 5.2 * U);
      if (host.headgear) HEADGEAR[host.headgear](parts, color);
    }),
    arm: build(parts => parts.rounded(color, 2.8 * U, 6.4 * U, 2.8 * U, 1.35 * U, 0, -2.6 * U, 0)),
    leg: build(parts => parts.rounded(dark, 3.6 * U, 4.4 * U, 4.6 * U, 1.4 * U, 0, -1.6 * U, 0.3 * U)),
    ring: new THREE.MeshBasicMaterial({ color, toneMapped: false }),
  };
  shells.set(key, shell);
  return shell;
}

let props = null;
function makeProps() {
  const build = fill => {
    const parts = new Parts();
    fill(parts);
    return parts.merge();
  };
  return {
    hammer: build(parts => {
      parts.pole("#8a5a36", 0.4 * U, 6 * U, 0, -5 * U, 2.6 * U, 6, [Math.PI / 2, 0, 0]);
      parts.box("#c3ccd2", 2.2 * U, 4.6 * U, 2.2 * U, 0, -5 * U, 5.6 * U);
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
    screen: new THREE.PlaneGeometry(17.4 * U, 11.6 * U),
    ring: new THREE.RingGeometry(0.56, 0.66, 32).rotateX(-Math.PI / 2),
    shadow: new THREE.CircleGeometry(0.55, 24).rotateX(-Math.PI / 2),
    shadowMaterial: new THREE.MeshBasicMaterial({ color: 0x010805, transparent: true, opacity: 0.45, depthWrite: false }),
    alarm: new THREE.MeshBasicMaterial({ color: STATE.permission.color, toneMapped: false }),
  };
}

const REST = {
  armLx: 0, armLz: -0.25, armRx: 0, armRz: 0.25, legs: 0,
  lean: 0, roll: 0, nod: LOOK_UP, tilt: 0, turn: 0, lift: 0, squash: 1, size: 1,
};

// Where every joint should be right now. `t` is the worker's own clock.
function poseFor(state, t, { walking, docked }) {
  const swing = Math.sin(t * 9);
  if (walking) {
    return { ...REST, armLx: swing * 0.6, armRx: -swing * 0.6, legs: swing * 0.6, lean: 0.1, roll: swing * 0.07, tilt: -swing * 0.04, lift: Math.abs(swing) * 0.04 };
  }
  if (docked) return { ...REST, size: DOCKED_SCALE, squash: 0.9, nod: 0, armLz: -0.1, armRz: 0.1, lift: 0.1 };
  switch (state) {
    case "running": {
      // Slow up, fast down: an even swing looks like waving.
      const beat = (t * 1.7) % 1;
      const raised = beat < 0.65 ? beat / 0.65 : 1 - (beat - 0.65) / 0.35;
      return { ...REST, armRx: -0.75 - raised * 1.5, armLx: -0.7, lean: 0.12 - raised * 0.1, nod: LOOK_UP + 0.14 - raised * 0.14 };
    }
    case "thinking":
      return { ...REST, tilt: Math.sin(t * 1.3) * 0.14, roll: Math.sin(t * 1.3 + 0.6) * 0.04, armRx: -1.9, armRz: -0.35 };
    case "editing": {
      const side = Math.sin(t * 2.2);
      return { ...REST, armLx: -1.35, armRx: -1.35, armLz: 0.15, armRz: -0.15, turn: side * 0.45, nod: LOOK_UP + 0.1, lift: Math.abs(Math.cos(t * 2.2)) * 0.05 };
    }
    case "permission": {
      const wave = Math.sin(t * 8) * 0.3;
      return { ...REST, armLz: -2.6 + wave, armRz: 2.6 + wave, lift: Math.abs(Math.sin(t * 5)) * 0.2 };
    }
    case "done": {
      const hop = Math.abs(Math.sin(t * 4));
      return { ...REST, armLz: -2.2, armRz: 2.2, lift: hop * 0.3, squash: 0.93 + hop * 0.12 };
    }
    default:
      return REST;
  }
}

export function createBot(hostId) {
  props ??= makeProps();
  faces ??= makeFaces();
  snooze ??= makeSnooze();
  const group = new THREE.Group();
  const figure = new THREE.Group();
  const head = new THREE.Group();
  head.position.y = HEAD_Y;
  const mesh = (parent, geometry, material = solidMaterial) => {
    const made = new THREE.Mesh(geometry, material);
    parent.add(made);
    return made;
  };
  const shell = shellFor(hostId, false);
  const body = mesh(figure, shell.body);
  const skull = mesh(head, shell.head);
  const screen = mesh(head, props.screen, faces.idle[0]);
  screen.position.set(0, HEAD_CENTER, 5.75 * U);
  const limb = (geometry, x, y) => {
    const made = mesh(figure, geometry);
    made.position.set(x, y, 0);
    return made;
  };
  const armL = limb(shell.arm, -SHOULDER.x, SHOULDER.y);
  const armR = limb(shell.arm, SHOULDER.x, SHOULDER.y);
  const legL = limb(shell.leg, -2.6 * U, 3.8 * U);
  const legR = limb(shell.leg, 2.6 * U, 3.8 * U);
  const hammer = mesh(armR, props.hammer);
  const crate = mesh(figure, props.crate);
  crate.position.set(0, 8 * U, 8.4 * U);
  const shadow = mesh(group, props.shadow, props.shadowMaterial);
  shadow.position.y = 0.035;
  const ring = mesh(group, props.ring, shell.ring);
  ring.position.y = 0.045;
  const sleep = new THREE.Sprite(snooze);
  sleep.scale.set(0.75, 0.56, 1);
  sleep.position.set(0.55, 1.95, 0);
  figure.add(head);
  group.add(figure, sleep);

  let now = { ...REST };

  // Returns true while any joint is still on its way somewhere.
  function update(state, time, dt, { walking, docked, calm }) {
    const grey = state === "stale";
    const look = shellFor(hostId, grey);
    if (body.geometry !== look.body) {
      body.geometry = look.body;
      skull.geometry = look.head;
      armL.geometry = armR.geometry = look.arm;
      legL.geometry = legR.geometry = look.leg;
    }
    ring.material = state === "permission" ? props.alarm : look.ring;
    const frames = faces[state] ?? faces.stale;
    screen.material = frames[calm ? 0 : Math.floor(time * 2.5) % frames.length];
    hammer.visible = state === "running" && !walking;
    crate.visible = state === "editing" && !walking;
    sleep.visible = docked;

    const goal = poseFor(state, calm ? 0.4 : time, { walking, docked });
    // Swings follow their curve exactly; easing them would shrink them.
    const step = calm ? 1 : 1 - Math.exp(-EASE * dt);
    let unsettled = false;
    const next = {};
    for (const key of Object.keys(REST)) {
      next[key] = now[key] + (goal[key] - now[key]) * step;
      if (Math.abs(goal[key] - next[key]) > SETTLED) unsettled = true;
    }
    now = next;
    armL.rotation.set(now.armLx, 0, now.armLz);
    armR.rotation.set(now.armRx, 0, now.armRz);
    legL.rotation.x = -now.legs;
    legR.rotation.x = now.legs;
    figure.rotation.set(now.lean, now.turn, now.roll);
    figure.position.y = now.lift;
    figure.scale.set(now.size / Math.sqrt(now.squash), now.size * now.squash, now.size / Math.sqrt(now.squash));
    head.rotation.set(now.nod, 0, now.tilt);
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
