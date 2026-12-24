// Starts the World page: polls the model, and draws only when it is worth it.
import * as THREE from "./three.module.js";
import { createApi } from "./api.js";
import { createApproval } from "./approval.js";
import { createCamera } from "./camera.js";
import { createCheers } from "./cheers.js";
import { createLabels } from "./labels.js";
import { createMilestones } from "./milestones.js";
import { firstBlocked, sessionToOpen } from "./panel-state.js";
import { createPanel } from "./panel.js";
import { createProjectCard } from "./project-card.js";
import { hoursOf } from "./daylight.js";
import { createEco } from "./eco.js";
import { createScene } from "./scene.js";
import { createSharpness } from "./sharpness.js";
import { cloudsMove, frameRate, summarize } from "./state.js";

const POLL_MS = 2000;
// A little more than one frame in the background, at 5 fps.
const MAX_STEP = 0.25;
const PIXEL_RATIO = { full: 1.5, eco: 1 };
const PLAZA_CENTER = new THREE.Vector3(0, 0, 0);
// Below this the panel would leave too little of the world, so it starts hidden.
const PANEL_MIN_WINDOW = 760;

const $ = id => document.getElementById(id);
const call = createApi(document.querySelector('meta[name="rafiq-token"]').content);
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
  // Both wipe the picture, so a frame has to be drawn straight after.
  const match = () => {
    canvas.width = renderer.domElement.width;
    canvas.height = renderer.domElement.height;
  };
  return {
    canvas,
    resize(width, height) {
      renderer.setSize(width, height, false);
      match();
    },
    // CSS stretches the canvas over the window whatever its size in pixels.
    sharpen(ratio) {
      if (ratio === renderer.getPixelRatio()) return;
      renderer.setPixelRatio(ratio);
      match();
    },
    // Must run straight after render(), before the browser clears its buffer.
    show: () => context.drawImage(renderer.domElement, 0, 0),
  };
}

function start(renderer) {
  const view = $("view");
  const screen = createScreen(renderer);
  view.append(screen.canvas);
  const world = createScene(renderer, () => wake(), project => {
    cheer(project);
    remember({ [project.id]: project.stage.id });
  });
  let turning = false;
  // Nobody has touched it yet, so opening it does not set the clouds going.
  let lastInput = -Infinity;
  // `rafiqWorldHour` lets tests/world_probe.py look at any time of day.
  const tellTime = () => world.setTime(window.rafiqWorldHour ?? hoursOf(new Date()));
  tellTime();
  const labels = createLabels($("labels"));
  let hovered = null;
  let urgent = null;
  let selected = null;
  let lastFrame = 0;
  let pending = 0;
  let contextLost = false;
  const sharpness = createSharpness();
  let fullRatio = PIXEL_RATIO.eco;
  const stats = { frames: 0, polls: 0, labels: 0 };

  const wake = () => {
    if (!pending) pending = requestAnimationFrame(refresh);
  };

  const pickAt = (x, y) => {
    if (x === null) return null;
    const pointer = new THREE.Vector2((x / view.clientWidth) * 2 - 1, 1 - (y / view.clientHeight) * 2);
    return world.pick(pointer, rig.camera);
  };
  const rig = createCamera(screen.canvas, {
    onChange() {
      turning = true;
      wake();
    },
    reducedMotion: () => motion.matches,
    onHover(x, y) {
      const next = pickAt(x, y);
      if (next === hovered) return;
      hovered = next;
      screen.canvas.style.cursor = next ? "pointer" : "grab";
      wake();
    },
    onClick(x, y) {
      const project = pickAt(x, y);
      if (project) select(project, sessionToOpen(world.projects.get(project)));
      else deselect();
    },
  });

  const approval = createApproval({
    call, onSettled: () => poll(), onMissed: missed => panel.warn(missed),
  });
  const panel = createPanel($("panel"), { call, approval, onSelect: select });
  const card = createProjectCard($("card"), {
    call,
    // Only the card: a request may be open in the panel, half read.
    onClose() {
      cardClosed = true;
      card.hide();
    },
    onSession(session) {
      if ($("panel").hidden) showPanel(true);
      panel.open(session);
    },
  });
  const milestones = createMilestones();
  const cheer = createCheers($("cheers"), id => select(id, null));
  let latest = null;
  let cardClosed = false;

  function showCard() {
    const project = latest?.projects.find(p => p.id === selected);
    if (project && !cardClosed) card.show(project, latest.generatedAt);
    else card.hide();
  }

  function select(project, session) {
    selected = project;
    cardClosed = false;
    // Sessions outside any project stand on the plaza, which has no building.
    rig.flyTo(world.buildings.get(project)?.center ?? PLAZA_CENTER);
    panel.select(project);
    if (session) panel.open(session);
    else panel.close();
    showCard();
    wake();
  }

  function deselect() {
    selected = null;
    panel.select(null);
    panel.close();
    card.hide();
    wake();
  }

  function overview() {
    deselect();
    rig.goHome();
  }

  // Zero while it is hidden.
  const panelWidth = () => $("panel").offsetWidth;
  const frameWorld = snap => rig.frame(world.landmarks(), panelWidth(), { snap });

  function showPanel(shown) {
    $("panel").hidden = !shown;
    $("toggle").textContent = shown ? "Hide agents" : "Show agents";
    $("toggle").setAttribute("aria-expanded", String(shown));
    frameWorld(false);
    wake();
  }

  function resize() {
    screen.resize(view.clientWidth, view.clientHeight);
    // Resizing wipes the canvas black, so the next frame has to be drawn even if
    // the frame rate cap would skip it.
    lastFrame = 0;
    frameWorld(true);
    wake();
  }

  // Whether the last refresh drew something and asked for this one at once.
  let drawn = false;
  let lastRefresh = 0;
  function refresh(time) {
    pending = 0;
    if (drawn) sharpness.waited((time - lastRefresh) / 1000);
    lastRefresh = time;
    drawn = false;
    frame(time);
    drawn &&= pending !== 0;
  }

  function frame(time) {
    const visible = { hidden: document.hidden, focused: document.hasFocus() };
    const rate = frameRate({ ...visible, busy: true, turning, party: world.isPartying() });
    if (rate === null) return;
    // 2 ms of slack, or a 60 Hz screen rounds 30 fps down to 20.
    if (time - lastFrame < 1000 / rate - 2) {
      wake();
      return;
    }
    const dt = Math.min((time - lastFrame) / 1000, MAX_STEP);
    lastFrame = time;
    const ratio = fullRatio * sharpness.next(dt, turning);
    // Without a context nothing would be drawn over the picture this wipes.
    if (!contextLost) screen.sharpen(ratio);
    turning = rig.update(dt);
    const drifting = cloudsMove({
      focused: visible.focused, sinceInput: (time - lastInput) / 1000, calm: motion.matches, eco: eco.isOn(),
    });
    if (drifting) world.drift(dt);
    const busy = world.animate(time / 1000, dt, motion.matches, rig.distance);
    renderer.render(world.scene, rig.camera);
    // A lost context renders nothing; keep the last good picture instead.
    if (!contextLost) screen.show();
    drawn = true;
    stats.labels = labels.update({
      places: world.labelled(), heads: world.workers.heads(), hiddenAt: world.workers.hiddenAt, camera: rig.camera,
      width: view.clientWidth, height: view.clientHeight, covered: panelWidth(), picked: new Set([hovered, selected]),
    });
    stats.frames += 1;
    // With nothing moving the loop ends; the next poll or gesture restarts it.
    if (frameRate({ ...visible, busy: busy || drifting || sharpness.pending(), turning, party: world.isPartying() })) wake();
  }

  // If this fails, the worst is one party too many on the next visit.
  function remember(stages) {
    if (Object.keys(stages).length) call("/api/world/seen", { method: "POST", body: { stages } });
  }

  function celebrate(model) {
    const { levelUps, finished, seen } = milestones.observe(model);
    for (const project of levelUps) world.celebrate(project, motion.matches);
    for (const session of finished) world.applaud(session, motion.matches);
    // One that has yet to be celebrated isn't seen until its party begins: the
    // page may be closed while it waits for its turn.
    const waits = new Set(levelUps.map(({ id }) => id));
    remember(Object.fromEntries(Object.entries(seen).filter(([id]) => !waits.has(id))));
  }

  function show(model) {
    tellTime();
    latest = model;
    // Before the scene, so the approvals still work if drawing ever fails.
    panel.update(model);
    urgent = firstBlocked(model.projects);
    const { projects, working, blocked } = summarize(model);
    $("summary").textContent = `${projects} projects · ${working} working`;
    $("blocked").textContent = blocked === 1 ? "1 needs approval" : `${blocked} need approval`;
    $("blocked").hidden = blocked === 0;
    const first = world.projects.size === 0;
    if (world.apply(model)) frameWorld(first);
    if (selected && !model.projects.some(p => p.id === selected)) deselect();
    showCard();
    celebrate(model);
    // Polls keep succeeding while the picture is gone, and must not hide why.
    if (contextLost) notice(LOST_GRAPHICS);
    else notice(projects ? "" : "No projects yet. Start a coding session and its building will appear here.");
    wake();
  }

  let timer = 0;
  let polling = false;
  async function poll() {
    clearTimeout(timer);
    if (document.hidden || polling) return;
    polling = true;
    try {
      const { ok, data } = await call("/api/world");
      if (ok) {
        stats.polls += 1;
        show(data);
      } else {
        // The last known world stays up, but must not pass for a live one.
        notice("Lost contact with Rafiq. Showing the last known state…");
      }
    } finally {
      // Even if drawing it failed: one bad model must not stop the polling.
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
  $("toggle").addEventListener("click", () => showPanel($("panel").hidden));
  $("blocked").addEventListener("click", () => {
    if (!urgent) return;
    if ($("panel").hidden) showPanel(true);
    select(urgent.project, urgent.session);
  });
  addEventListener("keydown", event => {
    if (event.key === "Escape") overview();
  });
  // Clouds drift only while someone is here to see them.
  for (const type of ["pointermove", "pointerdown", "wheel", "keydown"]) {
    addEventListener(type, () => {
      lastInput = performance.now();
      wake();
    }, { passive: true });
  }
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
      ...stats, eco: eco.isOn(), pixelRatio: renderer.getPixelRatio(), focused: document.hasFocus(), edges, distance: rig.distance, radius: world.radius, buildings: world.buildings.size, workers: world.workers.count(), crates: world.crates.count(), alarms: world.alarms.count(), partying: world.isPartying(),
      calls: renderer.info.render.calls, triangles: renderer.info.render.triangles,
      geometries: renderer.info.memory.geometries, textures: renderer.info.memory.textures,
      notice: $("notice").hidden ? "" : $("notice").textContent,
    };
  };

  const eco = createEco($("eco"), on => {
    fullRatio = Math.min(devicePixelRatio, on ? PIXEL_RATIO.eco : PIXEL_RATIO.full);
    screen.sharpen(fullRatio);
    world.setEco(on);
    resize();
  });
  resize();
  if (view.clientWidth < PANEL_MIN_WINDOW) showPanel(false);
  poll();
}

// "rafiq://" only means something inside the desktop window. Out here, because
// the way back has to work without 3D graphics too.
if (!/QtWebEngine/.test(navigator.userAgent)) $("back").href = "/";

let renderer = null;
try {
  renderer = new THREE.WebGLRenderer({ antialias: true, powerPreference: "low-power" });
} catch {
  notice("3D graphics aren't available on this PC. The Workspace Console still lists every session.");
}
if (renderer) {
  renderer.toneMapping = THREE.ACESFilmicToneMapping;
  start(renderer);
}
