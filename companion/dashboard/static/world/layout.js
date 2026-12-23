// Where things go. No Three.js and no DOM, so it runs under Node's test runner.

export const BUILDING_SPACING = 7.4;
const FIRST_RING_RADIUS = 12;
const RING_GAP = 9;
const WORLD_MARGIN = 6;
const TAU = Math.PI * 2;

export const ringRadius = ring => FIRST_RING_RADIUS + ring * RING_GAP;
export const ringCapacity = ring => Math.floor((TAU * ringRadius(ring)) / BUILDING_SPACING);

// A slot's place never depends on how many projects there are: a new project
// must not nudge the ones the user has already learned the position of.
export function slotPlace(slot) {
  let ring = 0;
  let index = slot;
  while (index >= ringCapacity(ring)) {
    index -= ringCapacity(ring);
    ring += 1;
  }
  const capacity = ringCapacity(ring);
  // Half a step on alternate rings, so a building isn't hidden behind another.
  const angle = ((index + (ring % 2) * 0.5) / capacity) * TAU + Math.PI;
  const radius = ringRadius(ring);
  return { ring, angle, x: Math.sin(angle) * radius, z: Math.cos(angle) * radius };
}

export function worldRadius(slots) {
  const outer = slots.reduce((max, slot) => Math.max(max, slotPlace(slot).ring), 0);
  return ringRadius(outer) + WORLD_MARGIN;
}

// Camera distance at which a disc of this radius fits the free part of the
// window. The projected disc is as wide as it is round but squashed by the
// camera's tilt, plus the height of the buildings standing on it.
export function fitDistance({ radius, height, fovDegrees, aspect, freeWidth, polar }) {
  const tanV = Math.tan((fovDegrees * Math.PI) / 360);
  const tanH = tanV * aspect * freeWidth;
  const halfHeight = radius * Math.cos(polar) + height * Math.sin(polar);
  const nearEdge = radius * Math.sin(polar);
  return Math.max(radius / tanH, halfHeight / tanV) + nearEdge * 0.55;
}

// Greedy label placement: the most important label wins a contested spot.
// Boxes are { id, x, y, width, height }, already sorted by importance.
export function visibleLabels(boxes) {
  const placed = [];
  for (const box of boxes) {
    const clash = placed.some(other =>
      Math.abs(box.x - other.x) < (box.width + other.width) / 2 &&
      Math.abs(box.y - other.y) < (box.height + other.height) / 2);
    if (!clash) placed.push(box);
  }
  return new Set(placed.map(box => box.id));
}
