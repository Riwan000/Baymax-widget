// The list of live agents at the side, with what can be done about each.
import { HOSTS, STATE, formatTokens } from "./palette.js";
import { groupAgents, sessionToOpen, settleOrder, sinceText } from "./panel-state.js";

const FOCUS_NOTE = {
  0: "Rafiq didn't answer. Try again in a moment.",
  404: "This session has ended.",
};
// How long an opened card is kept in view while its request loads and grows.
const REVEAL_MS = 3000;
const WARNING_MS = 20000;
const FOCUS_FAILED = "Its window couldn't be brought forward.";

function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

// Only on a real change, or a screen reader would repeat the list every poll
// and the user's text selection would be lost.
function write(node, text) {
  if (node.textContent !== text) node.textContent = text;
}

function button(className, onClick) {
  const node = element("button", className);
  node.type = "button";
  node.addEventListener("click", onClick);
  return node;
}

function arrange(parent, nodes) {
  nodes.forEach((node, i) => {
    if (parent.children[i] !== node) parent.insertBefore(node, parent.children[i] ?? null);
  });
}

export function createPanel(root, { call, approval, onSelect }) {
  const list = element("div", "agents");
  const empty = element("p", "empty", "No agents are running.");
  // Laid over the bottom edge: it must not push the list about.
  const warning = element("p", "warning");
  warning.setAttribute("role", "alert");
  // Empty space that stands in for agents that left, see holdStill.
  const above = element("div", "");
  const below = element("div", "");
  root.append(element("h2", "", "Agents"), empty, above, list, legend(), below, warning);
  const groups = new Map();
  const cards = new Map();
  let projects = [];
  let order = [];
  let opened = null;
  let openedAt = 0;
  let warningTimer = 0;

  // --- One agent ---

  function createCard(id) {
    const card = { id, projectId: null, session: null, root: element("li", "agent") };
    card.head = button("head", () => {
      if (opened === id) close();
      else onSelect(card.projectId, id);
    });
    card.dot = element("i", "dot");
    card.name = element("span", "host");
    card.state = element("span", "state");
    card.head.append(card.dot, card.name, card.state);
    card.head.setAttribute("aria-expanded", "false");
    card.body = element("div", "body");
    card.body.hidden = true;
    card.facts = element("p", "facts");
    card.note = element("p", "note");
    card.note.setAttribute("role", "status");
    card.jump = button("jump", () => jump(card));
    card.jump.textContent = "Go to its window";
    card.unreachable = element("p", "facts", "Rafiq can't bring this agent's window forward.");
    card.body.append(card.facts, card.jump, card.unreachable, card.note);
    card.root.append(card.head, card.body);
    cards.set(id, card);
    return card;
  }

  async function jump(card) {
    card.jump.disabled = true;
    write(card.note, "");
    const { ok, status } = await call(`/api/sessions/${encodeURIComponent(card.id)}/focus`, { method: "POST" });
    card.jump.disabled = false;
    if (!ok) write(card.note, FOCUS_NOTE[status] ?? FOCUS_FAILED);
  }

  function factsOf(session, now) {
    return [
      session.model,
      session.tool && ["running", "editing", "permission"].includes(session.state) && `using ${session.tool}`,
      session.contextWindow && `${formatTokens(session.contextWindow)} context`,
      session.startedAt && `started ${sinceText(session.startedAt, now)}`,
      session.updatedAt && `active ${sinceText(session.updatedAt, now)}`,
    ].filter(Boolean).join(" · ");
  }

  function fillCard(card, projectId, session, now) {
    const host = HOSTS[session.host] ?? HOSTS.unknown;
    card.projectId = projectId;
    card.session = session;
    card.root.classList.toggle("blocked", session.state === "permission");
    card.dot.style.background = host.color;
    write(card.name, session.model ? `${host.label} · ${session.model}` : host.label);
    write(card.state, STATE[session.state].label);
    card.state.style.color = STATE[session.state].color;
    if (opened !== card.id) return;
    write(card.facts, factsOf({ ...session, model: "" }, now));
    card.jump.hidden = !session.canFocus;
    card.unreachable.hidden = session.canFocus;
    approval.sync(session);
  }

  // --- Opening one ---

  function close() {
    const card = cards.get(opened);
    opened = null;
    approval.close();
    approval.root.remove();
    if (!card) return;
    card.body.hidden = true;
    card.head.setAttribute("aria-expanded", "false");
    write(card.note, "");
  }

  function open(id) {
    if (opened === id) return;
    close();
    const card = cards.get(id);
    if (!card) return;
    opened = id;
    openedAt = performance.now();
    card.body.prepend(approval.root);
    card.body.hidden = false;
    card.head.setAttribute("aria-expanded", "true");
    fillCard(card, card.projectId, card.session, Date.now() / 1000);
    card.root.scrollIntoView({ block: "nearest" });
  }

  // The request arrives after the card has opened, and can push the buttons
  // below the window.
  new ResizeObserver(() => {
    if (opened && performance.now() - openedAt < REVEAL_MS) cards.get(opened).root.scrollIntoView({ block: "nearest" });
  }).observe(approval.root);

  // An answer that failed after its card was closed. Said out loud, or the
  // user would go on believing it had been passed on.
  function warn({ sessionId, message }) {
    const card = cards.get(sessionId);
    const name = projects.find(p => p.id === card?.projectId)?.name;
    write(warning, name ? `${name}: ${message}` : message);
    clearTimeout(warningTimer);
    warningTimer = setTimeout(() => write(warning, ""), WARNING_MS);
  }

  // --- The list ---

  function createGroup(id) {
    const group = { root: element("section", "group"), sessions: element("ul", ""), order: [] };
    group.head = button("project", () => onSelect(id, sessionToOpen(projects.find(p => p.id === id))));
    group.root.append(group.head, group.sessions);
    groups.set(id, group);
    return group;
  }

  // By pointer or keyboard. A button only clicked keeps the focus long after
  // the pointer has left, so plain focus would freeze the list for good.
  const isInUse = () => root.matches(":hover") || Boolean(root.querySelector(":focus-visible"));

  function update(model) {
    const inUse = isInUse();
    const card = cards.get(opened);
    const top = () => card.root.getBoundingClientRect().top;
    const before = card && top();
    refresh(model, inUse);
    if (!card || opened !== card.id) return;
    if (inUse) holdStill(top, before);
    if (Math.abs(top() - before) >= 1) approval.settle();
  }

  // Agents coming and going above slide the open card, and Approve could end up
  // under a click meant for something else. Scrolling back makes up for it
  // where there is room to scroll, and empty space where there isn't.
  function holdStill(top, before) {
    root.scrollTop += top() - before;
    const left = top() - before;
    if (left <= -1) above.style.height = `${above.offsetHeight - left}px`;
    if (left >= 1) {
      // Enough to scroll that far even when the list doesn't fill the panel.
      below.style.height = `${root.scrollTop + left + root.clientHeight - below.offsetTop}px`;
      root.scrollTop += left;
    }
  }

  function refresh(model, inUse) {
    if (!inUse) {
      above.style.height = "";
      below.style.height = "";
    }
    projects = groupAgents(model.projects);
    const live = new Map(projects.map(p => [p.id, p]));
    const seen = new Set(projects.flatMap(p => p.sessions.map(s => s.id)));
    if (opened && !seen.has(opened)) close();
    for (const [id, card] of cards) {
      if (seen.has(id)) continue;
      card.root.remove();
      cards.delete(id);
    }
    for (const [id, group] of groups) {
      if (live.has(id)) continue;
      group.root.remove();
      groups.delete(id);
    }
    for (const project of projects) {
      const group = groups.get(project.id) ?? createGroup(project.id);
      write(group.head, project.name);
      for (const session of project.sessions) {
        fillCard(cards.get(session.id) ?? createCard(session.id), project.id, session, model.generatedAt);
      }
      group.order = settleOrder(group.order, project.sessions.map(s => s.id), inUse);
      arrange(group.sessions, group.order.map(id => cards.get(id).root));
    }
    order = settleOrder(order, projects.map(p => p.id), inUse);
    arrange(list, order.map(id => groups.get(id).root));
    empty.hidden = projects.length > 0;
  }

  function select(projectId) {
    for (const [id, group] of groups) group.root.classList.toggle("selected", id === projectId);
    groups.get(projectId)?.root.scrollIntoView({ block: "nearest" });
  }

  return { update, open, close, select, warn };
}

function legend() {
  const root = element("details", "legend");
  root.append(element("summary", "", "What the colours mean"));
  const table = (title, entries) => {
    const items = element("ul", "");
    for (const { label, color } of entries) {
      const item = element("li", "");
      const dot = element("i", "dot");
      dot.style.background = color;
      item.append(dot, label);
      items.append(item);
    }
    root.append(element("h3", "", title), items);
  };
  table("Robot colour: which tool", Object.values(HOSTS));
  table("Beacon colour: what it is doing", Object.values(STATE));
  return root;
}
