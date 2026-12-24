// Compares one world model with the next. No Three.js and no DOM.

export const ACTIVE_STATES = new Set(["permission", "editing", "running", "thinking", "done"]);

export const isActive = project => ACTIVE_STATES.has(project.state);

// What a building's shape is made from. Anything else (state, tokens) is
// applied to the standing building, which is far cheaper than rebuilding it.
const shapeKey = project => JSON.stringify([
  project.name, project.type, project.slot, project.stage.id, project.stage.progress,
  project.stage.source,
]);

export function diffWorld(previous, model) {
  // "Unsorted" has no slot or stage: it is a place for workers, not a building.
  const buildings = model.projects.filter(p => p.slot !== null && p.stage);
  const next = new Map(buildings.map(p => [p.id, p]));
  const added = [];
  const reshaped = [];
  const updated = [];
  for (const [id, project] of next) {
    const before = previous.get(id);
    if (!before) added.push(project);
    else if (shapeKey(before) !== shapeKey(project)) reshaped.push(project);
    else updated.push(project);
  }
  const removed = [...previous.keys()].filter(id => !next.has(id));
  return { next, added, reshaped, updated, removed };
}

export function summarize(model) {
  const sessions = model.projects.flatMap(p => p.sessions);
  return {
    projects: model.projects.filter(p => p.slot !== null).length,
    working: sessions.filter(s => ACTIVE_STATES.has(s.state) && s.state !== "permission").length,
    blocked: sessions.filter(s => s.state === "permission").length,
  };
}

const LABEL_RANK = { permission: 0, editing: 1, running: 1, thinking: 1, done: 2, stale: 3, idle: 4, offline: 5 };

export const byLabelPriority = (a, b) =>
  LABEL_RANK[a.state] - LABEL_RANK[b.state] || b.lastUsedAt - a.lastUsedAt;

// Frames per second worth drawing. Null means stop: nothing can be seen. Only
// the camera needs more: at 30, zooming felt laggy, and it is over in a moment.
// The rest of the PC is running the user's projects, so robots and clouds get by
// on 15, and on 5 in the background. A celebration is over in seconds, and
// fireworks jerk below 30.
export function frameRate({ hidden, focused, busy, turning = false, party = false }) {
  if (hidden) return null;
  if (!busy && !turning && !party) return 0;
  if (!focused) return party ? 15 : 5;
  if (turning) return 60;
  return party ? 30 : 15;
}

const CLOUD_SECONDS = 10;

// Clouds alone must never keep an unattended World drawing.
export const cloudsMove = ({ focused, sinceInput, calm, eco }) =>
  focused && !calm && !eco && sinceInput < CLOUD_SECONDS;
