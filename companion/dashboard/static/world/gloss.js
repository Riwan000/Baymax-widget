// Polished metal and tight rubber. What they mirror is painted once: a picture
// of the real surroundings would have to be redrawn as the day goes by, and
// without anything to mirror, gold is just brown.
import * as THREE from "./three.module.js";
import { canvasTexture } from "./parts.js";

// A photographer's studio as a mirror ball shows it: bright above, a dark line
// at the horizon, a warm floor, and a window.
function chrome(ctx, w) {
  const room = ctx.createLinearGradient(0, 0, 0, w);
  for (const [at, color] of [[0, "#ffffff"], [0.2, "#e9edf2"], [0.4, "#a9adb3"], [0.5, "#4a4440"], [0.56, "#2c2622"], [0.66, "#7d7063"], [0.82, "#d8c8b2"], [1, "#6a5d50"]]) room.addColorStop(at, color);
  ctx.fillStyle = room;
  ctx.fillRect(0, 0, w, w);
  ctx.fillStyle = "#ffffff";
  ctx.beginPath();
  ctx.ellipse(w * 0.32, w * 0.27, w * 0.09, w * 0.16, 0.5, 0, Math.PI * 2);
  ctx.fill();
  ctx.fillStyle = "rgba(255,255,255,.75)";
  ctx.fillRect(w * 0.76, w * 0.3, w * 0.05, w * 0.34);
}

function rubber(ctx, w) {
  const round = ctx.createRadialGradient(w * 0.4, w * 0.34, 0, w * 0.5, w * 0.5, w * 0.52);
  for (const [at, color] of [[0, "#e6e6e6"], [0.45, "#b9b9b9"], [0.8, "#808080"], [0.93, "#8f8f8f"], [1, "#c4c4c4"]]) round.addColorStop(at, color);
  ctx.fillStyle = round;
  ctx.fillRect(0, 0, w, w);
  // The sky in it, and a smaller one from below.
  const shine = ctx.createRadialGradient(w * 0.33, w * 0.26, 0, w * 0.33, w * 0.26, w * 0.13);
  for (const [at, color] of [[0, "rgba(255,255,255,1)"], [0.5, "rgba(255,255,255,.85)"], [1, "rgba(255,255,255,0)"]]) shine.addColorStop(at, color);
  ctx.fillStyle = shine;
  ctx.fillRect(0, 0, w, w);
}

const glossy = paint => new THREE.MeshMatcapMaterial({ vertexColors: true, matcap: canvasTexture(256, 256, paint) });

let made = null;
export function gloss() {
  made ??= { metal: glossy(chrome), rubber: glossy(rubber) };
  return made;
}
