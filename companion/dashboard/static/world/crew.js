// Who stands where at one project, and how they walk there. No Three.js and no
// DOM. Positions are { x, z } on the project's own plot, whose front is +z.

export const MAX_WORKERS = 4;
export const SPOT_X = [-1, 1, -2.75, 2.75];
export const SPOT_Z = 4;
export const DOCK_Z = 2.5;
export const DOOR = { x: 0, z: 1.7 };
// Between the docks and the row of working robots.
const AISLE_Z = 3.3;
const TOP_SPEED = 2.4;
const ACCELERATION = 7;
const PERSONAL_SPACE = 1.1;
const PUSH = 2.5;
const ARRIVED = 0.05;
// Someone standing in the way can hold a walker up, but not for good.
const PATIENCE_SECONDS = 6;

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

export const createWalker = (x, z) => ({ x, z, vx: 0, vz: 0, path: [], waited: 0 });

export const isWalking = walker => walker.path.length > 0;

export function goTo(walker, points) {
  walker.path = points;
  walker.waited = 0;
}

const spotOf = spot => ({ x: SPOT_X[spot], z: SPOT_Z });
export const routeIn = spot => [{ x: DOOR.x, z: AISLE_Z }, { x: SPOT_X[spot], z: AISLE_Z }, spotOf(spot)];
export const routeToWork = spot => [spotOf(spot)];
export const routeToDock = spot => [{ x: SPOT_X[spot], z: DOCK_Z }];
export const routeOut = spot => [{ x: SPOT_X[spot], z: AISLE_Z }, { x: DOOR.x, z: AISLE_Z }, DOOR];

// Moves one walker along its path. `others` are the ones to keep clear of.
export function walk(walker, others, dt) {
  if (!isWalking(walker)) return;
  const [next, ...later] = walker.path;
  const dx = next.x - walker.x;
  const dz = next.z - walker.z;
  const distance = Math.hypot(dx, dz);
  walker.waited += dt;
  // Corners are cut; only the last point has to be reached exactly.
  if (distance < (later.length ? 0.35 : ARRIVED) || walker.waited > PATIENCE_SECONDS) {
    walker.path = later;
    walker.waited = 0;
    if (!later.length) Object.assign(walker, { x: next.x, z: next.z, vx: 0, vz: 0 });
    return;
  }
  // Slow enough to stop in time at the end of the path.
  const speed = later.length ? TOP_SPEED : Math.min(TOP_SPEED, Math.sqrt(2 * ACCELERATION * distance) * 0.6);
  let wantX = (dx / distance) * speed;
  let wantZ = (dz / distance) * speed;
  for (const other of others) {
    const awayX = walker.x - other.x;
    const awayZ = walker.z - other.z;
    const gap = Math.hypot(awayX, awayZ);
    // Its own destination is always allowed, or it could never arrive.
    if (gap >= PERSONAL_SPACE || gap < 1e-6 || distance < 0.5) continue;
    const push = (PUSH * (PERSONAL_SPACE - gap)) / PERSONAL_SPACE / gap;
    wantX += awayX * push;
    wantZ += awayZ * push;
  }
  const change = Math.hypot(wantX - walker.vx, wantZ - walker.vz);
  const blend = change > 0 ? Math.min(1, (ACCELERATION * dt) / change) : 0;
  walker.vx += (wantX - walker.vx) * blend;
  walker.vz += (wantZ - walker.vz) * blend;
  // Never past the target in one step, however long the frame took.
  const step = Math.min(1, distance / Math.max(Math.hypot(walker.vx, walker.vz) * dt, 1e-6));
  walker.x += walker.vx * dt * step;
  walker.z += walker.vz * dt * step;
}
