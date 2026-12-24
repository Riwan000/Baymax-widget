// What is worth celebrating between two polls. No Three.js and no DOM.

// A turn shorter than this is a question answered, not a piece of work done.
export const WORK_SECONDS = 60;
const WORKING = new Set(["running", "editing", "thinking", "permission"]);
// A stage nobody has set says "building" by default. Finding the real one is
// news about what we know, not about the project.
const isReal = stage => Boolean(stage) && stage.source !== "default";

// OpenCode never says that it is done, it just goes quiet.
const isDone = session => session.state === "done" || (session.host === "opencode" && session.state === "idle");

export function createMilestones() {
  // The service remembers the stages between visits, so one reached while this
  // page was closed is celebrated too. This is for until it has heard of them.
  const shown = new Map();
  const workingSince = new Map();

  function stagesOf(projects) {
    const levelUps = [];
    const seen = {};
    for (const project of projects) {
      if (project.slot === null || !isReal(project.stage)) continue;
      const { id, stage } = project;
      const before = shown.get(id) ?? project.seenStage ?? null;
      if (before === stage.id) continue;
      if (before !== null && stage.id > before) levelUps.push(project);
      shown.set(id, stage.id);
      seen[id] = stage.id;
    }
    return { levelUps, seen };
  }

  function finishedOf(projects, now) {
    const finished = [];
    const present = new Set();
    for (const session of projects.flatMap(project => project.sessions)) {
      present.add(session.id);
      if (WORKING.has(session.state)) {
        if (!workingSince.has(session.id)) workingSince.set(session.id, now);
        continue;
      }
      const since = workingSince.get(session.id);
      workingSince.delete(session.id);
      if (since !== undefined && isDone(session) && now - since >= WORK_SECONDS) finished.push(session.id);
    }
    for (const id of [...workingSince.keys()]) if (!present.has(id)) workingSince.delete(id);
    return finished;
  }

  return {
    // `levelUps` are projects that reached a new stage, `finished` the sessions
    // that completed something, `seen` the stages to have remembered.
    observe({ projects, generatedAt }) {
      return { ...stagesOf(projects), finished: finishedOf(projects, generatedAt) };
    },
  };
}
