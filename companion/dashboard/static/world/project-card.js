// What is known about the project the user clicked, and the ways into it.
import { HOSTS, STAGE_NAME, STAGE_NOTE, STATE, TYPE_NAME, formatTokens } from "./palette.js";
import { groupAgents, settleOrder, sinceText } from "./panel-state.js";

const STAGES = 9;
const MAX_AGENTS = 4;
const MAX_TASK = 160;
const NOTE_MS = 6000;
const PLACES = { folder: "Open folder", terminal: "Open terminal" };
const FAILED = {
  0: "Rafiq didn't answer. Try again in a moment.",
  404: "That folder isn't there any more.",
};

function element(tag, className, text = "") {
  const node = document.createElement(tag);
  node.className = className;
  node.textContent = text;
  return node;
}

// Only on a real change, or a screen reader would repeat it on every poll.
function write(node, text) {
  if (node.textContent !== text) node.textContent = text;
}

export const lastActive = project =>
  project.sessions.reduce((latest, session) => Math.max(latest, session.updatedAt), project.lastUsedAt || 0);

// Which agents are listed, and in what order. Those on show keep their places:
// the service sorts by who was active last, so two busy ones would swap under
// the pointer. Those that wait for the user take the place of ones that don't.
export function listAgents(previous, project) {
  const sorted = groupAgents([project])[0]?.sessions ?? [];
  const byId = new Map(sorted.map(session => [session.id, session]));
  const order = settleOrder(previous, sorted.map(({ id }) => id), true).map(id => byId.get(id));
  const listed = order.slice(0, MAX_AGENTS);
  const isBlocked = session => session.state === "permission";
  for (const left of order.slice(MAX_AGENTS).filter(isBlocked)) {
    const place = listed.findLastIndex(session => !isBlocked(session));
    if (place >= 0) listed[place] = left;
  }
  return listed;
}

// One line, whatever the user or the agent wrote.
export function taskText(task) {
  const line = String(task ?? "").replace(/\s+/g, " ").trim();
  return line.length > MAX_TASK ? `${line.slice(0, MAX_TASK - 1)}…` : line;
}

export function stageText({ id, source }) {
  const note = STAGE_NOTE[source];
  return `Stage ${id} of ${STAGES}: ${STAGE_NAME[id]}${note ? ` (${note})` : ""}`;
}

export function createProjectCard(root, { call, onClose, onSession }) {
  const head = element("div", "card-head");
  const name = element("h2", "");
  const close = element("button", "card-close", "×");
  close.type = "button";
  close.setAttribute("aria-label", "Close");
  close.addEventListener("click", onClose);
  head.append(name, close);
  const stage = element("p", "card-stage");
  const steps = element("div", "card-steps");
  steps.setAttribute("aria-hidden", "true");
  steps.append(...Array.from({ length: STAGES }, () => element("i", "")));
  const facts = element("dl", "card-facts");
  const fact = label => {
    const value = element("dd", "");
    const pair = element("div", "");
    pair.append(element("dt", "", label), value);
    facts.append(pair);
    return value;
  };
  const today = fact("Tokens today");
  const lifetime = fact("All time");
  const active = fact("Last active");
  const agents = element("ul", "card-agents");
  const actions = element("div", "card-actions");
  const note = element("p", "card-note");
  note.setAttribute("role", "status");
  const openers = Object.entries(PLACES).map(([where, label]) => {
    const opener = element("button", "", label);
    opener.type = "button";
    opener.addEventListener("click", () => enter(opener, where));
    return opener;
  });
  actions.append(...openers);
  root.append(head, stage, steps, facts, agents, actions, note);

  let shown = null;
  let noteTimer = 0;
  // What each session is working on. Fetched for this card alone: the World's
  // own model, asked for every two seconds, holds no text of the user's.
  let tasks = new Map();
  let asked = "";

  function say(text) {
    write(note, text);
    clearTimeout(noteTimer);
    if (text) noteTimer = setTimeout(() => write(note, ""), NOTE_MS);
  }

  async function enter(opener, where) {
    // Not `disabled`, which would take the focus off it.
    if (opener.getAttribute("aria-disabled") === "true") return;
    const { id } = shown;
    opener.setAttribute("aria-disabled", "true");
    say("");
    const { ok, status } = await call("/api/world/open", { method: "POST", body: { project: id, where } });
    opener.setAttribute("aria-disabled", "false");
    if (!ok && shown?.id === id) say(FAILED[status] ?? "It couldn't be opened.");
  }

  async function askTasks(project) {
    const key = project.sessions.map(s => `${s.id}|${s.state}|${s.updatedAt}`).join();
    if (key === asked) return;
    asked = key;
    if (!key) return;
    const { ok, data } = await call("/api/sessions");
    // Another project may have been clicked meanwhile.
    if (asked !== key) return;
    if (!ok || !Array.isArray(data)) {
      asked = "";
      return;
    }
    tasks = new Map(data.map(session => [session.id, taskText(session.task)]));
    fillAgents(shown);
  }

  function agentRow(id) {
    const root = element("li", "");
    const open = element("button", "card-agent");
    open.type = "button";
    open.title = "Show it in the list";
    open.addEventListener("click", () => onSession(id));
    const dot = element("i", "dot");
    const host = element("span", "host");
    const state = element("span", "state");
    const task = element("p", "card-task");
    open.append(dot, host, state);
    root.append(open, task);
    return { root, dot, host, state, task };
  }

  // Rows are kept and only rewritten: a new one would drop the focus, and a
  // click that had begun on the old one.
  let rows = new Map();
  const quiet = element("li", "card-quiet");
  function fillAgents(project) {
    const listed = listAgents([...rows.keys()], project);
    rows = new Map(listed.map(({ id }) => [id, rows.get(id) ?? agentRow(id)]));
    for (const session of listed) {
      const { dot, host, state, task } = rows.get(session.id);
      const { label, color } = HOSTS[session.host] ?? HOSTS.unknown;
      dot.style.background = color;
      write(host, label);
      write(state, STATE[session.state].label);
      state.style.color = STATE[session.state].color;
      write(task, tasks.get(session.id) ?? "");
      task.hidden = !tasks.get(session.id);
    }
    const more = project.sessions.length - listed.length;
    write(quiet, more ? `and ${more} more` : "No agent is working here.");
    quiet.hidden = listed.length > 0 && !more;
    const wanted = [...[...rows.values()].map(({ root: row }) => row), quiet];
    for (const child of [...agents.children]) if (!wanted.includes(child)) child.remove();
    wanted.forEach((node, i) => {
      if (agents.children[i] !== node) agents.insertBefore(node, agents.children[i] ?? null);
    });
  }

  function show(project, now) {
    if (shown?.id !== project.id) {
      say("");
      tasks = new Map();
      rows = new Map();
    }
    shown = project;
    root.hidden = false;
    root.classList.toggle("blocked", project.state === "permission");
    write(name, project.name);
    const isProject = Boolean(project.stage);
    for (const part of [steps, facts, actions]) part.hidden = !isProject;
    if (isProject) {
      write(stage, [stageText(project.stage), TYPE_NAME[project.type]].filter(Boolean).join(" · "));
      [...steps.children].forEach((step, i) => step.classList.toggle("done", i < project.stage.id));
      write(today, `≈${formatTokens(project.tokens.today)}`);
      write(lifetime, `≈${formatTokens(project.tokens.lifetime)}`);
      write(active, sinceText(lastActive(project), now) || "unknown");
    } else {
      write(stage, "Agents that don't belong to a known project.");
    }
    fillAgents(project);
    askTasks(project);
  }

  return {
    show,
    hide() {
      shown = null;
      asked = "";
      root.hidden = true;
    },
  };
}
