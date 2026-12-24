// Orbit, zoom and fly-to. The angles are clamped so the world can't flip over
// or be seen from underneath.
import * as THREE from "./three.module.js";
import { FACING } from "./layout.js";

const MIN_POLAR = 0.25;
const MAX_POLAR = 1.5;
const HOME = { azimuth: FACING, polar: 1.03 };
const FOCUS_DISTANCE = 22;
const MIN_DISTANCE = 12;
const EASE_PER_SECOND = 4;
// A flight may take its time. The wheel is in the user's hand, and at the pace of
// a flight the zoom trailed most of a second behind it.
const ZOOM_EASE_PER_SECOND = 14;
const DRAG_SPEED = 0.005;
const CLICK_SLOP = 5;
const SETTLED = { azimuth: 0.0005, polar: 0.0005, distance: 0.03, panX: 0.3, panY: 0.3 };
const EDGE_MARGIN = 0.06;
// Kept clear above the highest point, for the label that stands there.
const LABEL_ROOM = 0.12;

export function createCamera(element, { onChange, onClick, onHover, reducedMotion }) {
  const camera = new THREE.PerspectiveCamera(36, 1, 0.5, 1500);
  const now = { azimuth: HOME.azimuth, polar: HOME.polar, distance: 60, panX: 0, panY: 0, target: new THREE.Vector3() };
  const goal = { azimuth: HOME.azimuth, polar: HOME.polar, distance: 60, panX: 0, panY: 0, target: new THREE.Vector3() };
  let landmarks = [];
  let reserved = 0;
  let homeDistance = 60;
  // Pans slide the finished picture, in pixels, to centre it in the free area.
  let homePan = { x: 0, y: 0 };
  let atHome = true;
  let zooming = false;

  function pose(view) {
    const flat = Math.sin(view.polar) * view.distance;
    camera.position.set(
      view.target.x + flat * Math.sin(view.azimuth),
      view.target.y + Math.cos(view.polar) * view.distance,
      view.target.z + flat * Math.cos(view.azimuth),
    );
    camera.lookAt(view.target);
    const { clientWidth: width, clientHeight: height } = element;
    camera.setViewOffset(width, height, view.panX, view.panY, width, height);
    camera.updateMatrixWorld();
  }

  // Where the landmarks land on screen from this distance, unpanned.
  function extent(distance) {
    pose({ ...HOME, distance, panX: 0, panY: 0, target: new THREE.Vector3() });
    const box = new THREE.Box2();
    const point = new THREE.Vector3();
    for (const landmark of landmarks) {
      point.copy(landmark).project(camera);
      box.expandByPoint(point);
    }
    return box;
  }

  // Tried out rather than derived: perspective, tilt and the panel interact,
  // and getting this wrong hides a building behind the panel.
  function measureHome() {
    homePan = { x: reserved / 2, y: 0 };
    if (!landmarks.length) return;
    const free = {
      left: -1 + EDGE_MARGIN, right: 1 - (2 * reserved) / element.clientWidth - EDGE_MARGIN,
      bottom: -1 + EDGE_MARGIN, top: 1 - EDGE_MARGIN - LABEL_ROOM,
    };
    let low = MIN_DISTANCE;
    let high = 1200;
    for (let i = 0; i < 16; i++) {
      const middle = (low + high) / 2;
      const { min, max } = extent(middle);
      if (max.x - min.x < free.right - free.left && max.y - min.y < free.top - free.bottom) high = middle;
      else low = middle;
    }
    homeDistance = high;
    const { min, max } = extent(homeDistance);
    homePan = {
      x: ((min.x + max.x - free.left - free.right) / 4) * element.clientWidth,
      y: (-(min.y + max.y - free.bottom - free.top) / 4) * element.clientHeight,
    };
  }

  function goHome({ snap = false } = {}) {
    atHome = true;
    // The nearest whole turn, so the camera never unwinds the user's spinning.
    goal.azimuth = HOME.azimuth + Math.round((now.azimuth - HOME.azimuth) / (Math.PI * 2)) * Math.PI * 2;
    goal.polar = HOME.polar;
    goal.distance = homeDistance;
    goal.panX = homePan.x;
    goal.panY = homePan.y;
    goal.target.set(0, 0, 0);
    if (snap || reducedMotion()) jump();
    onChange();
  }

  function jump() {
    Object.assign(now, { azimuth: goal.azimuth, polar: goal.polar, distance: goal.distance, panX: goal.panX, panY: goal.panY });
    now.target.copy(goal.target);
  }

  function flyTo(point) {
    atHome = false;
    zooming = false;
    goal.target.copy(point);
    goal.distance = Math.min(FOCUS_DISTANCE, homeDistance);
    goal.panX = reserved / 2;
    goal.panY = 0;
    if (reducedMotion()) jump();
    onChange();
  }

  // Frames exactly these points; the caller decides how much of the shore is
  // among them.
  function frame(points, reservedPixels, { snap }) {
    landmarks = points;
    const shift = (reservedPixels - reserved) / 2;
    reserved = reservedPixels;
    const { clientWidth: width, clientHeight: height } = element;
    camera.aspect = width / height;
    measureHome();
    if (atHome) goHome({ snap });
    else {
      // Keeps the user's own view, centred in the space there is now.
      goal.panX += shift;
      if (snap || reducedMotion()) now.panX = goal.panX;
      pose(now);
      onChange();
    }
  }

  // Returns true while still moving.
  function update(dt) {
    const step = 1 - Math.exp(-EASE_PER_SECOND * dt);
    const zoomStep = zooming ? 1 - Math.exp(-ZOOM_EASE_PER_SECOND * dt) : step;
    let moving = false;
    for (const key of ["azimuth", "polar", "distance", "panX", "panY"]) {
      const gap = goal[key] - now[key];
      if (Math.abs(gap) > SETTLED[key]) moving = true;
      now[key] += gap * (key === "distance" ? zoomStep : step);
    }
    if (now.target.distanceTo(goal.target) > 0.01) moving = true;
    now.target.lerp(goal.target, step);
    pose(now);
    return moving;
  }

  let drag = null;
  element.addEventListener("pointerdown", event => {
    drag = { x: event.clientX, y: event.clientY, travelled: 0 };
    element.setPointerCapture(event.pointerId);
  });
  element.addEventListener("pointermove", event => {
    if (!drag) {
      onHover(event.clientX, event.clientY);
      return;
    }
    const dx = event.clientX - drag.x;
    const dy = event.clientY - drag.y;
    drag.travelled += Math.abs(dx) + Math.abs(dy);
    drag.x = event.clientX;
    drag.y = event.clientY;
    if (drag.travelled < CLICK_SLOP) return;
    atHome = false;
    goal.azimuth -= dx * DRAG_SPEED;
    goal.polar = THREE.MathUtils.clamp(goal.polar - dy * DRAG_SPEED, MIN_POLAR, MAX_POLAR);
    // A drag follows the hand; only flights ease.
    now.azimuth = goal.azimuth;
    now.polar = goal.polar;
    onChange();
  });
  const release = event => {
    if (drag && drag.travelled < CLICK_SLOP && event.type === "pointerup") onClick(event.clientX, event.clientY);
    drag = null;
  };
  element.addEventListener("pointerup", release);
  element.addEventListener("pointercancel", release);
  element.addEventListener("pointerleave", () => onHover(null));
  element.addEventListener("wheel", event => {
    event.preventDefault();
    atHome = false;
    zooming = true;
    goal.distance = THREE.MathUtils.clamp(goal.distance * Math.exp(event.deltaY * 0.001), MIN_DISTANCE, homeDistance * 1.4);
    if (reducedMotion()) now.distance = goal.distance;
    onChange();
  }, { passive: false });

  return { camera, update, frame, flyTo, goHome, get distance() { return now.distance; } };
}
