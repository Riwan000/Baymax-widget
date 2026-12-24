// The project card: what it says, and that a late answer never lands on the
// wrong project. A handful of fake elements stands in for the browser.
import assert from "node:assert/strict";
import { test } from "node:test";

class Node {
  constructor(tag) {
    Object.assign(this, { tag, children: [], attributes: {}, listeners: {}, style: {}, hidden: false, disabled: false, own: "", classes: new Set() });
    this.classList = { toggle: (name, on) => (on ? this.classes.add(name) : this.classes.delete(name)) };
  }
  set textContent(text) { this.own = text; this.children = []; }
  get textContent() { return this.own + this.children.map(c => (c.hidden ? "" : c.textContent ?? c)).join(" "); }
  append(...nodes) { this.children.push(...nodes); }
  insertBefore(node, before) {
    node.remove();
    this.children.splice(before ? this.children.indexOf(before) : this.children.length, 0, node);
    node.parent = this;
  }
  remove() { if (this.parent) this.parent.children = this.parent.children.filter(c => c !== this); this.parent = null; }
  getAttribute(name) { return this.attributes[name] ?? null; }
  setAttribute(name, value) { this.attributes[name] = value; }
  addEventListener(type, run) { this.listeners[type] = run; }
  find(text) { return this.children.flatMap(c => (c.tag === "button" && c.textContent.includes(text) ? [c] : c.find?.(text) ?? []))[0]; }
}
globalThis.document = { createElement: tag => new Node(tag) };
const { createProjectCard, lastActive, listAgents, stageText, taskText } = await import("../../companion/dashboard/static/world/project-card.js");

const NOW = 100000;
const session = (id, over = {}) => ({ id, host: "claude", state: "running", updatedAt: NOW - 120, ...over });
const project = (id, over = {}) => ({
  id, name: id.toUpperCase(), type: "client", state: "running", lastUsedAt: NOW - 7200, sessions: [],
  stage: { id: 6, source: "harness" }, tokens: { today: 12300, lifetime: 4300000 }, ...over,
});
const tick = () => new Promise(resolve => setImmediate(resolve));

function card(answer) {
  const root = new Node("section");
  const calls = [];
  const opened = [];
  const made = createProjectCard(root, {
    call: (path, options) => { calls.push([path, options?.body]); return answer(path, options); },
    onClose() {}, onSession: id => opened.push(id),
  });
  return { root, calls, opened, ...made };
}
const tasks = (...rows) => async () => ({ ok: true, status: 200, data: rows });

test("it tells the stage, the tokens and when somebody last worked", () => {
  assert.equal(stageText({ id: 7, source: "default" }), "Stage 7 of 9: building (stage assumed)");
  assert.equal(lastActive(project("a", { sessions: [session("s")] })), NOW - 120);
  assert.equal(lastActive(project("a")), NOW - 7200);
  const { root, show, calls } = card(tasks());
  show(project("a"), NOW);
  for (const text of ["A", "Stage 6 of 9: skeleton · client", "≈12k", "≈4.3M", "2 h ago", "No agent is working here."]) {
    assert.ok(root.textContent.includes(text), text);
  }
  assert.deepEqual(calls, [], "nothing to ask for without agents");
});

test("a task is one short line", () => {
  assert.equal(taskText("fix\n\n  the   bug "), "fix the bug");
  assert.equal(taskText(null), "");
  assert.equal(taskText("x".repeat(500)).length, 160);
});

test("each agent's task is shown, and only asked for again when something happened", async () => {
  const { root, show, calls, opened } = card(tasks({ id: "s", task: "fix the bug" }, { id: "other", task: "secret" }));
  const shown = project("a", { sessions: [session("s")] });
  show(shown, NOW);
  await tick();
  assert.ok(root.textContent.includes("fix the bug"));
  assert.ok(!root.textContent.includes("secret"));
  show(shown, NOW + 2);
  assert.equal(calls.length, 1);
  root.find("Claude Code").listeners.click();
  assert.deepEqual(opened, ["s"]);
});

test("the buttons open the project on show, and say so when it fails", async () => {
  let status = 200;
  const { root, show, calls } = card(async () => ({ ok: status === 200, status }));
  show(project("a"), NOW);
  await root.find("Open folder").listeners.click();
  await root.find("Open terminal").listeners.click();
  assert.deepEqual(calls, [
    ["/api/world/open", { project: "a", where: "folder" }], ["/api/world/open", { project: "a", where: "terminal" }],
  ]);
  status = 404;
  await root.find("Open folder").listeners.click();
  assert.ok(root.textContent.includes("isn't there any more"));
  assert.equal(root.find("Open folder").getAttribute("aria-disabled"), "false");
  show(project("b"), NOW);
  assert.ok(!root.textContent.includes("isn't there any more"));
});

test("an answer that comes after another project was clicked is dropped", async () => {
  const waiting = [];
  const { root, show, hide } = card(() => new Promise(resolve => waiting.push(resolve)));
  show(project("a", { sessions: [session("s")] }), NOW);
  show(project("b", { sessions: [session("t")] }), NOW);
  waiting[0]({ ok: true, data: [{ id: "s", task: "old" }, { id: "t", task: "early" }] });
  await tick();
  assert.ok(!root.textContent.includes("early"));
  hide();
  waiting[1]({ ok: true, data: [{ id: "t", task: "late" }] });
  await tick();
  assert.equal(root.hidden, true);
  assert.ok(!root.textContent.includes("late"));
});

test("agents without a project get no buttons that lead nowhere", () => {
  const { root, show } = card(tasks());
  show(project("unsorted", { stage: null, sessions: [session("s")] }), NOW);
  assert.ok(!root.textContent.includes("Open folder"));
  assert.ok(root.textContent.includes("don't belong to a known project"));
});

test("agents keep their rows and places while they work, so a click lands where it was aimed", () => {
  const { root, show } = card(tasks());
  const [a, b] = [session("a", { host: "claude" }), session("b", { host: "opencode" })];
  show(project("p", { sessions: [a, b] }), NOW);
  const rows = ["Claude Code", "OpenCode"].map(name => root.find(name));
  const list = root.children.find(node => node.className === "card-agents");
  const places = () => list.children.map(row => row.textContent.includes("Claude Code"));
  const before = places();
  show(project("p", { sessions: [{ ...b, updatedAt: NOW }, { ...a, state: "editing" }] }), NOW);
  assert.deepEqual(["Claude Code", "OpenCode"].map(name => root.find(name)), rows, "the same elements");
  assert.deepEqual(places(), before);
  assert.ok(root.textContent.includes("editing"));
});

test("one that waits for the user is listed, however many there are", () => {
  const many = ["a", "b", "c", "d", "e", "f"].map((id, i) => session(id, { startedAt: i }));
  const shown = listAgents([], project("p", { sessions: many })).map(s => s.id);
  assert.deepEqual(shown, ["a", "b", "c", "d"]);
  many[5] = { ...many[5], state: "permission" };
  assert.deepEqual(listAgents(shown, project("p", { sessions: many })).map(s => s.id), ["a", "b", "c", "f"]);
  many[1] = { ...many[1], state: "permission" };
  assert.deepEqual(new Set(listAgents(shown, project("p", { sessions: many })).map(s => s.id)), new Set(["a", "b", "c", "f"]), "both");
});

test("a failed click isn't reported on the next project", async () => {
  const waiting = [];
  const { root, show } = card(() => new Promise(resolve => waiting.push(resolve)));
  show(project("a"), NOW);
  const click = root.find("Open folder").listeners.click();
  root.find("Open folder").listeners.click();
  assert.equal(waiting.length, 1, "nor opened twice by an impatient double click");
  show(project("b"), NOW);
  waiting[0]({ ok: false, status: 502 });
  await click;
  assert.ok(!root.textContent.includes("couldn't be opened"));
});
