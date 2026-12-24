// The robots' screens: the companion's old TV, 24 by 16 chunky pixels. The state
// shows as a shape as well as a colour, so it can be read without colour.
import * as THREE from "./three.module.js";
import { STATE } from "./palette.js";
import { canvasTexture } from "./parts.js";

export const COLUMNS = 24;
export const ROWS = 16;
const CELL = 12;
const GLASS = "#040b08";
// How far a lit pixel's glow reaches, in pixels, and how strong it is.
const GLOW = { reach: 3.2, strength: 0.13, most: 0.5 };
const EYE = "#b8ff00";
const HOT = "#f0ffc0";
const WHITE = "#ffffff";

// "#" lit, "o" a bright spot. Each is drawn from its top left pixel.
const SPRITES = {
  open: ["o###", "####", "####", "####", "####"],
  half: ["####", "####", "####"],
  shut: ["####"],
  dot: [".##.", "####", "####", ".##."],
  line: ["##########"],
  cursor: ["##", "##", "##", "##"],
  alarm: ["####", "####", "####", "####", "####", "####", "####", ".##.", "....", "####", "####", "####"],
  tick: [
    "..........##", ".........###", "........###.", ".......###..", "##....###...",
    "###..###....", ".######.....", "..####......", "...##.......",
  ],
  question: [".######.", "########", "##....##", "......##", "....####", "...###..", "...##...", "........", "...##...", "...##..."],
};
const EYES = [7, 13];

export const FACES = {
  // Mostly open, with a blink now and then.
  running: [...Array(9).fill([["open", EYES[0], 5, EYE], ["open", EYES[1], 5, EYE]]),
    [["shut", EYES[0], 8, EYE], ["shut", EYES[1], 8, EYE]]],
  // Eyes down on the page, with a line of text and a cursor below them.
  editing: [[["half", EYES[0], 4, STATE.editing.color], ["half", EYES[1], 4, STATE.editing.color],
    ["line", 5, 11, STATE.editing.color], ["cursor", 17, 9, WHITE]]],
  thinking: [0, 1, 2].map(lit => [0, 1, 2].map(i =>
    ["dot", 4 + i * 6, i === lit ? 5 : 7, i === lit ? STATE.thinking.color : "#3f5f86"])),
  permission: [[["alarm", 10, 2, WHITE]]],
  done: [[["tick", 6, 3, "#4dffb0"]]],
  stale: [[["question", 8, 3, "#a8b5b0"]]],
  asleep: [[["shut", EYES[0], 8, EYE], ["shut", EYES[1], 8, EYE]]],
};

// [column, row, colour] of every lit pixel.
export const pixelsOf = frame => frame.flatMap(([name, left, top, color]) =>
  SPRITES[name].flatMap((line, y) => [...line].flatMap((mark, x) =>
    (mark === "." ? [] : [[left + x, top + y, mark === "o" ? HOT : color]]))));

const channels = hex => [1, 3, 5].map(i => parseInt(hex.slice(i, i + 2), 16));

// The glow is worked out per pixel of the TV, so that it looks pixelated too.
function unlit(lit, x, y) {
  const edge = Math.max(0, 1 - (Math.abs(x - 11.5) / 13.5) ** 4) * Math.max(0, 1 - (Math.abs(y - 7.5) / 9.5) ** 4);
  const sum = [6, 22, 15].map(c => c * edge);
  for (const [px, py, color] of lit) {
    const near = Math.exp(-((px - x) ** 2 + (py - y) ** 2) / GLOW.reach) * GLOW.strength;
    channels(color).forEach((c, i) => { sum[i] += c * near; });
  }
  const most = 255 * GLOW.most;
  return `rgb(${sum.map(c => Math.round(Math.min(most, c))).join()})`;
}

// The window's reflection on the curved glass, as on the taskbar.
function shine(ctx, width, height) {
  const light = ctx.createLinearGradient(width * 0.04, height * 0.02, width * 0.26, height * 0.36);
  light.addColorStop(0, "rgba(255,255,255,0)");
  light.addColorStop(0.45, "rgba(255,255,255,0.34)");
  light.addColorStop(1, "rgba(255,255,255,0)");
  ctx.fillStyle = light;
  ctx.beginPath();
  ctx.ellipse(width * 0.16, height * 0.17, width * 0.15, height * 0.075, 0.62, 0, Math.PI * 2);
  ctx.fill();
}

function paint(frame, alarm) {
  const map = canvasTexture(COLUMNS * CELL, ROWS * CELL, (ctx, width, height) => {
    ctx.fillStyle = alarm ? STATE.permission.color : GLASS;
    ctx.fillRect(0, 0, width, height);
    // Two scanlines to a pixel.
    const cell = (x, y, color) => {
      ctx.fillStyle = color;
      for (const half of [0, CELL / 2]) ctx.fillRect(x * CELL + 1, y * CELL + half + 1, CELL - 1, CELL / 2 - 1);
    };
    const lit = pixelsOf(frame);
    // The alarm stays plain: it has to be read from the far end of the island.
    if (!alarm) {
      for (let y = 0; y < ROWS; y++) for (let x = 0; x < COLUMNS; x++) cell(x, y, unlit(lit, x, y));
    }
    for (const [x, y, color] of lit) cell(x, y, color);
    if (!alarm) shine(ctx, width, height);
  });
  return new THREE.MeshBasicMaterial({ map, toneMapped: false });
}

export function makeFaces() {
  // Frames that look the same share one picture.
  const made = new Map();
  const material = (state, frame) => {
    const key = JSON.stringify([state === "permission", frame]);
    if (!made.has(key)) made.set(key, paint(frame, state === "permission"));
    return made.get(key);
  };
  return Object.fromEntries(Object.entries(FACES).map(([state, frames]) =>
    [state, frames.map(frame => material(state, frame))]));
}
