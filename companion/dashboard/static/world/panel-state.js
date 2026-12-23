// What the side panel lists and in which order. No DOM.
import { byLabelPriority } from "./state.js";

// Steps, not the finer label ranks: agents flip between running, thinking and
// editing all the time, and a list that reshuffled on each flip would be
// impossible to click.
const STEP = { permission: 0, editing: 1, running: 1, thinking: 1, done: 1, stale: 2, idle: 2, offline: 3 };

const bySession = (a, b) => STEP[a.state] - STEP[b.state] || a.startedAt - b.startedAt || (a.id < b.id ? -1 : 1);
const byGroup = (a, b) => STEP[a.state] - STEP[b.state] || (a.slot ?? Infinity) - (b.slot ?? Infinity);

// One group per project that has agents, those needing the user first.
export function groupAgents(projects) {
  return projects
    .filter(project => project.sessions.length)
    .map(({ id, name, state, slot, sessions }) => ({ id, name, state, slot, sessions: [...sessions].sort(bySession) }))
    .sort(byGroup);
}

// While the user is in the panel nothing may move under the pointer, least of
// all on its way to an Approve button: known ids keep their place and new ones
// go to the end.
export function settleOrder(previous, wanted, inUse) {
  if (!inUse) return wanted;
  const present = new Set(wanted);
  const kept = previous.filter(id => present.has(id));
  const known = new Set(kept);
  return [...kept, ...wanted.filter(id => !known.has(id))];
}

// Which session a click on a project means: the one that needs the user, or
// the only one there is. With several to choose from, none.
export function sessionToOpen(project) {
  const blocked = project.sessions.filter(s => s.state === "permission").sort(bySession);
  if (blocked.length) return blocked[0].id;
  return project.sessions.length === 1 ? project.sessions[0].id : null;
}

export function firstBlocked(projects) {
  const project = projects.filter(p => p.state === "permission").sort(byLabelPriority)[0];
  return project ? { project: project.id, session: sessionToOpen(project) } : null;
}

export function sinceText(stamp, now) {
  const minutes = Math.floor(Math.max(0, now - stamp) / 60);
  if (!stamp) return "";
  if (minutes < 1) return "just now";
  if (minutes < 60) return `${minutes} min ago`;
  const hours = Math.floor(minutes / 60);
  return hours < 24 ? `${hours} h ago` : `${Math.floor(hours / 24)} d ago`;
}
