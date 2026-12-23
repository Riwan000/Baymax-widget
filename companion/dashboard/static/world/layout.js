// Where things go. No Three.js and no DOM, so it runs under Node's test runner.

export const BUILDING_SPACING = 7.4;
const FIRST_RING_RADIUS = 12;
const RING_GAP = 9;
const WORLD_MARGIN = 6;
const TAU = Math.PI * 2;
// Every building faces the default camera. Facing the plaza, as they first did,
// half of them turned their backs and hid their own workers.
export const FACING = 0.55;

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

// Where a label may move to, in label widths and heights, nearest first.
const LABEL_MOVES = [0, -0.45, 0.45]
  .flatMap(x => [0, -0.6, -1.1, -1.6, 0.8].map(y => ({ x, y })))
  .sort((a, b) => Math.hypot(a.x, a.y) - Math.hypot(b.x, b.y));

const overlaps = (a, b) =>
  Math.abs(a.x - b.x) < (a.width + b.width) / 2 && Math.abs(a.y - b.y) < (a.height + b.height) / 2;

// Greedy label placement: the most important label picks its spot first.
// Boxes are { id, x, y, width, height }, already sorted by importance. A label
// never covers another label, and covers as little as it can of `keepClear`
// (the workers, each with a `weight`). Returns Map(id -> { x, y }); a label
// that isn't in it has no room.
export function placeLabels(boxes, keepClear = []) {
  const placed = [];
  const spots = new Map();
  for (const box of boxes) {
    let best = null;
    let least = Infinity;
    for (const move of LABEL_MOVES) {
      const spot = { ...box, x: box.x + move.x * box.width, y: box.y + move.y * box.height };
      if (placed.some(other => overlaps(spot, other))) continue;
      const harm = keepClear.reduce((sum, other) => sum + (overlaps(spot, other) ? other.weight : 0), 0);
      if (harm < least) [best, least] = [spot, harm];
      if (!harm) break;
    }
    if (!best) continue;
    placed.push(best);
    spots.set(box.id, { x: best.x, y: best.y });
  }
  return spots;
}
