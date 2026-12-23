// Who stands where at one project, and how they walk there. No Three.js and no
// DOM. Positions are { x, z } on the project's own plot, whose front is +z.

export const MAX_WORKERS = 4;
export const SPOT_X = [-1.35, 1.35, -3.1, 3.1];
export const SPOT_Z = 4.3;
export const DOCK_Z = 2.5;
export const DOOR = { x: 0, z: 1.7 };
// The clear strip between the docks and the row of working robots.
export const AISLE_Z = 3.4;
const TOP_SPEED = 3;
const ACCELERATION = 7;
const ARRIVED = 0.05;
const SAME_COLUMN = 0.2;

const RESTING = new Set(["idle", "stale"]);

// Gives sessions their spots: { spots: Map(session id -> spot), hidden }.
// A session keeps its spot for life. The exception is a blocked session with
// no spot, which takes a resting one's, or else a busy one's: it must never be
// the one not shown.
export function assignSpots(previous, sessions) {
  const spots = new Map();
  for (const { id } of sessions) {
    if (previous.has(id)) spots.set(id, previous.get(id));
  }
  const taken = new Set(spots.values());
  const free = SPOT_X.map((_, i) => i).filter(i => !taken.has(i));
  const blockedFirst = (a, b) => (b.state === "permission") - (a.state === "permission");
  const waiting = sessions.filter(s => !spots.has(s.id))
    .sort((a, b) => blockedFirst(a, b) || a.startedAt - b.startedAt || (a.id < b.id ? -1 : 1));
  for (const session of waiting) {
    if (free.length) {
      spots.set(session.id, free.shift());
      continue;
    }
    if (session.state !== "permission") continue;
    const seated = sessions.filter(s => spots.has(s.id) && s.state !== "permission");
    const giveWay = seated.find(s => RESTING.has(s.state)) ?? seated[0];
    if (!giveWay) continue;
    spots.set(session.id, spots.get(giveWay.id));
    spots.delete(giveWay.id);
  }
  return { spots, hidden: sessions.length - spots.size };
}

export const createWalker = (x, z) => ({ x, z, vx: 0, vz: 0, path: [] });

export const isWalking = walker => walker.path.length > 0;

// Where a worker belongs right now.
export function homeOf(spot, { leaving, resting }) {
  if (leaving) return DOOR;
  return { x: SPOT_X[spot], z: resting ? DOCK_Z : SPOT_Z };
}

export const isAt = (walker, place) => walker.x === place.x && walker.z === place.z;

export const isHeadingFor = (walker, place) => {
  const end = walker.path.at(-1);
  return Boolean(end) && end.x === place.x && end.z === place.z;
};

// Sideways only along the aisle, so no route from anywhere crosses a dock or
// someone standing at their spot. Workers of one building also take turns (see
// workers.js), which is why nobody has to steer around anybody.
export function goTo(walker, end) {
  walker.path = Math.abs(end.x - walker.x) < SAME_COLUMN
    ? [end]
    : [{ x: walker.x, z: AISLE_Z }, { x: end.x, z: AISLE_Z }, end];
}

// Moves one walker along its path.
export function walk(walker, dt) {
  if (!isWalking(walker)) return;
  const [next, ...later] = walker.path;
  const dx = next.x - walker.x;
  const dz = next.z - walker.z;
  const distance = Math.hypot(dx, dz);
  // Corners are cut a little; only the last point is reached exactly.
  if (distance < (later.length ? 0.15 : ARRIVED)) {
    walker.path = later;
    if (!later.length) Object.assign(walker, { x: next.x, z: next.z, vx: 0, vz: 0 });
    return;
  }
  // Slow enough to stop at the next point: a wide turn would clip a dock.
  const speed = Math.min(TOP_SPEED, 0.5 + Math.sqrt(2 * ACCELERATION * distance) * 0.6);
  const wantX = (dx / distance) * speed;
  const wantZ = (dz / distance) * speed;
  const change = Math.hypot(wantX - walker.vx, wantZ - walker.vz);
  const blend = change > 0 ? Math.min(1, (ACCELERATION * 3 * dt) / change) : 0;
  walker.vx += (wantX - walker.vx) * blend;
  walker.vz += (wantZ - walker.vz) * blend;
  // Never past the target in one step, however long the frame took.
  const step = Math.min(1, distance / Math.max(Math.hypot(walker.vx, walker.vz) * dt, 1e-6));
  walker.x += walker.vx * dt * step;
  walker.z += walker.vz * dt * step;
}
