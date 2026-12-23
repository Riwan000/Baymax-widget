// Where things go. No Three.js and no DOM, so it runs under Node's test runner.

// Every building faces the default camera. Facing the plaza, as they first did,
// half of them turned their backs and hid their own workers.
export const FACING = 0.55;
// City blocks, not rings: plots that all face one way only fit together
// without overlapping on a grid. On rings, workers stood inside the building
// next door. Rows are far enough apart that a tall building doesn't hide the
// workers of the one behind it.
export const COLUMN_GAP = 8.6;
export const ROW_GAP = 12;
const WORLD_MARGIN = 7;
const EMPTY_WORLD_RADIUS = 18;

const reach = cell => Math.hypot(cell.column * COLUMN_GAP, cell.row * ROW_GAP);
let cells = [];

// The nearest blocks to the plaza first. The order is fixed, so a slot's place
// never depends on how many projects there are: a new project must not nudge
// the ones the user has already learned the position of.
function cellFor(slot) {
  for (let size = 4; cells.length <= slot; size *= 2) {
    // Only blocks nearer than the edge of the area searched: beyond it, a
    // nearer one could still be missing from the list.
    const complete = size * Math.min(COLUMN_GAP, ROW_GAP);
    const found = [];
    for (let row = -size; row <= size; row++) {
      for (let column = -size; column <= size; column++) {
        const cell = { row, column };
        // The middle block is the plaza.
        if ((row || column) && reach(cell) <= complete) found.push(cell);
      }
    }
    cells = found.sort((a, b) => reach(a) - reach(b) || a.row - b.row || a.column - b.column);
  }
  return cells[slot];
}

export function slotPlace(slot) {
  const { row, column } = cellFor(slot);
  const right = column * COLUMN_GAP;
  const front = row * ROW_GAP;
  return {
    row, column,
    x: right * Math.cos(FACING) + front * Math.sin(FACING),
    z: -right * Math.sin(FACING) + front * Math.cos(FACING),
  };
}

export function worldRadius(slots) {
  const furthest = slots.reduce((max, slot) => Math.max(max, reach(cellFor(slot))), 0);
  return Math.max(furthest + WORLD_MARGIN, EMPTY_WORLD_RADIUS);
}

// Where a label may move to, in label widths and heights, nearest first.
const LABEL_MOVES = [0, -0.45, 0.45]
  .flatMap(x => [0, -0.6, -1.1, -1.6, 0.8].map(y => ({ x, y })))
  .sort((a, b) => Math.hypot(a.x, a.y) - Math.hypot(b.x, b.y));

const ROOM_TO_SPARE = 1.3;

const overlaps = (a, b) =>
  Math.abs(a.x - b.x) < (a.width + b.width) / 2 && Math.abs(a.y - b.y) < (a.height + b.height) / 2;

// Greedy label placement: the most important label picks its spot first.
// Boxes are { id, x, y, width, height }, already sorted by importance. A label
// never covers another label, and covers as little as it can of `keepClear`
// (the workers, each with a `weight`). Returns Map(id -> { x, y, move }); a label
// that isn't in it has no room. `previous` is the last result: a label stays
// where it was unless somewhere else is better, or it would flicker about. It
// goes back to its own place only once that is clear with room to spare.
export function placeLabels(boxes, keepClear = [], previous = new Map()) {
  const placed = [];
  const spots = new Map();
  for (const box of boxes) {
    let best = null;
    let least = Infinity;
    const last = previous.get(box.id)?.move;
    const roomy = { ...box, width: box.width * ROOM_TO_SPARE, height: box.height * ROOM_TO_SPARE };
    const staysMoved = last && [...placed, ...keepClear].some(other => overlaps(roomy, other));
    for (const move of staysMoved ? [last, ...LABEL_MOVES] : LABEL_MOVES) {
      const spot = { ...box, x: box.x + move.x * box.width, y: box.y + move.y * box.height, move };
      if (placed.some(other => overlaps(spot, other))) continue;
      const harm = keepClear.reduce((sum, other) => sum + (overlaps(spot, other) ? other.weight : 0), 0);
      if (harm < least) [best, least] = [spot, harm];
      if (!harm) break;
    }
    if (!best) continue;
    placed.push(best);
    spots.set(box.id, { x: best.x, y: best.y, move: best.move });
  }
  return spots;
}
