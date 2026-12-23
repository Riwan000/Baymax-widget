// Starts the World page: polls the model, and draws only when it is worth it.
import * as THREE from "./three.module.js";
import { createCamera } from "./camera.js";
import { createLabels } from "./labels.js";
import { createScene } from "./scene.js";
import { frameRate, summarize } from "./state.js";

const POLL_MS = 2000;
const POLL_TIMEOUT_MS = 8000;
const RELOAD_GAP_MS = 15000;
const MAX_STEP = 0.1;

const $ = id => document.getElementById(id);
const token = document.querySelector('meta[name="rafiq-token"]').content;
const motion = matchMedia("(prefers-reduced-motion: reduce)");

const LOST_GRAPHICS = "The graphics driver restarted. If the world doesn't come back, close this window and open it again.";

function notice(text) {
  $("notice").textContent = text;
  $("notice").hidden = !text;
}

// The WebGL canvas is never put on the page. QtWebEngine often showed it before
// the GPU had finished, or on refreshes the frame rate cap skipped, and the
// scene vanished for a moment: 43 blinks in 6 seconds. A plain canvas holding a
// copy of the last finished frame has nothing to race with. Grabs made inside
// the app never showed the blinking, so check for it on the real screen.
function createScreen(renderer) {
  const canvas = document.createElement("canvas");
  // willReadFrequently keeps this canvas in ordinary memory, off the GPU.
  const context = canvas.getContext("2d", { alpha: false, willReadFrequently: true });
  return {
    canvas,
    resize(width, height) {
      renderer.setSize(width, height, false);
      canvas.width = renderer.domElement.width;
      canvas.height = renderer.domElement.height;
    },
    // Must run straight after render(), before the browser clears its buffer.
    show: () => context.drawImage(renderer.domElement, 0, 0),
  };
}

function start(renderer) {
  const view = $("view");
  const screen = createScreen(renderer);
  view.append(screen.canvas);
  const world = createScene(renderer);
  const labels = createLabels($("labels"));
  let hovered = null;
  let selected = null;
  let lastFrame = 0;
  let pending = 0;
  let contextLost = false;
  const stats = { frames: 0, polls: 0, labels: 0 };

  const wake = () => {
    if (!pending) pending = requestAnimationFrame(frame);
  };

  const pickAt = (x, y) => {
    if (x === null) return null;
    const pointer = new THREE.Vector2((x / view.clientWidth) * 2 - 1, 1 - (y / view.clientHeight) * 2);
    return world.pick(pointer, rig.camera);
  };
  const rig = createCamera(screen.canvas, {
    onChange: wake,
    reducedMotion: () => motion.matches,
    onHover(x, y) {
      const next = pickAt(x, y);
      if (next === hovered) return;
      hovered = next;
      screen.canvas.style.cursor = next ? "pointer" : "grab";
      wake();
    },
    onClick(x, y) {
      selected = pickAt(x, y);
      if (selected) rig.flyTo(world.buildings.get(selected).center);
      wake();
    },
  });

  function overview() {
    selected = null;
    rig.goHome();
  }

  const frameWorld = snap => rig.frame(world.landmarks(), $("panel")?.offsetWidth ?? 0, { snap });

  function resize() {
    screen.resize(view.clientWidth, view.clientHeight);
    frameWorld(true);
    wake();
  }

  function frame(time) {
    pending = 0;
    const visible = { hidden: document.hidden, focused: document.hasFocus() };
    const rate = frameRate({ ...visible, busy: true });
    if (rate === null) return;
    // 2 ms of slack, or a 60 Hz screen rounds 30 fps down to 20.
    if (time - lastFrame < 1000 / rate - 2) {
      wake();
      return;
    }
    const dt = Math.min((time - lastFrame) / 1000, MAX_STEP);
    lastFrame = time;
    const moving = rig.update(dt);
    const busy = world.animate(time / 1000, dt, motion.matches);
    renderer.render(world.scene, rig.camera);
    // A lost context renders nothing; keep the last good picture instead.
    if (!contextLost) screen.show();
    stats.labels = labels.update({
      places: world.labelled(), heads: world.workers.heads(), hiddenAt: world.workers.hiddenAt, camera: rig.camera,
      width: view.clientWidth, height: view.clientHeight, picked: new Set([hovered, selected]),
    });
    stats.frames += 1;
    // With nothing moving the loop ends; the next poll or gesture restarts it.
    if (frameRate({ ...visible, busy: moving || busy })) wake();
  }

  function show(model) {
    const { projects, working, blocked } = summarize(model);
    $("summary").textContent = `${projects} projects · ${working} working`;
    $("blocked").textContent = blocked === 1 ? "1 needs approval" : `${blocked} need approval`;
    $("blocked").hidden = blocked === 0;
    const first = world.projects.size === 0;
    if (world.apply(model)) frameWorld(first);
    if (selected && !world.projects.has(selected)) selected = null;
    // Polls keep succeeding while the picture is gone, and must not hide why.
    if (contextLost) notice(LOST_GRAPHICS);
    else notice(projects ? "" : "No projects yet. Start a coding session and its building will appear here.");
    wake();
  }

  function reloadForNewToken() {
    // The server restarted with a new token, and only a fresh page carries it.
    // Spaced out, so a server that keeps refusing can't cause a reload loop.
    const last = Number(sessionStorage.getItem("reloadedAt") || 0);
    if (Date.now() - last < RELOAD_GAP_MS) return;
    sessionStorage.setItem("reloadedAt", String(Date.now()));
    location.reload();
  }

  let timer = 0;
  let polling = false;
  async function poll() {
    clearTimeout(timer);
    if (document.hidden || polling) return;
    polling = true;
    try {
      const response = await fetch("/api/world", {
        headers: { "X-Rafiq-Token": token }, signal: AbortSignal.timeout(POLL_TIMEOUT_MS),
      });
      if (response.status === 401) reloadForNewToken();
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const model = await response.json();
      stats.polls += 1;
      show(model);
    } catch {
      // The last known world stays up, but must not pass for a live one.
      notice("Lost contact with Rafiq. Showing the last known state…");
    } finally {
      polling = false;
      timer = setTimeout(poll, POLL_MS);
    }
  }

  renderer.domElement.addEventListener("webglcontextlost", event => {
    event.preventDefault();
    contextLost = true;
    notice(LOST_GRAPHICS);
  });
  renderer.domElement.addEventListener("webglcontextrestored", () => {
    contextLost = false;
    renderer.shadowMap.needsUpdate = true;
    notice("");
    wake();
  });
  $("overview").addEventListener("click", overview);
  addEventListener("keydown", event => {
    if (event.key === "Escape") overview();
  });
  addEventListener("resize", resize);
  addEventListener("focus", wake);
  document.addEventListener("visibilitychange", () => {
    if (document.hidden) return;
    lastFrame = performance.now();
    wake();
    poll();
  });

  // Read by tests/world_probe.py; nothing in the page depends on it.
  window.rafiqWorldStats = () => {
    const edges = { left: 1, right: -1, top: -1, bottom: 1 };
    for (const corner of world.landmarks()) {
      corner.project(rig.camera);
      edges.left = Math.min(edges.left, corner.x);
      edges.right = Math.max(edges.right, corner.x);
      edges.bottom = Math.min(edges.bottom, corner.y);
      edges.top = Math.max(edges.top, corner.y);
    }
    return {
      ...stats, edges, distance: rig.distance, radius: world.radius, buildings: world.buildings.size, workers: world.workers.count(),
      calls: renderer.info.render.calls, triangles: renderer.info.render.triangles,
      geometries: renderer.info.memory.geometries, textures: renderer.info.memory.textures,
      notice: $("notice").hidden ? "" : $("notice").textContent,
    };
  };

  resize();
  poll();
}

let renderer = null;
try {
  renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "low-power" });
} catch {
  notice("3D graphics aren't available on this PC. The Workspace Console still lists every session.");
}
if (renderer) {
  renderer.setPixelRatio(Math.min(devicePixelRatio, 1.5));
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  start(renderer);
}
