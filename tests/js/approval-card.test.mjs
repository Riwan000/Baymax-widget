// The card's own wiring, on a stand-in for the few DOM features it uses. How it
// looks and scrolls for real needs a browser.
import assert from "node:assert/strict";
import test from "node:test";

import { ARM_DELAY_MS } from "../../companion/dashboard/static/world/approval-state.js";

class FakeNode {
  constructor(tag) {
    Object.assign(this, { tag, children: [], attributes: {}, listeners: {}, writes: 0, scrollTop: 0, clientHeight: 100, scrollHeight: 100, content: "" });
  }
  get textContent() { return this.content; }
  set textContent(value) { this.content = value; this.writes += 1; }
  setAttribute(name, value) { this.attributes[name] = value; }
  append(...nodes) { this.children.push(...nodes); }
  addEventListener(type, run) { this.listeners[type] = run; }
  focus() { document.activeElement = this; }
  fire(type, event = {}) { if (!(type === "click" && this.disabled)) this.listeners[type]?.(event); }
}
globalThis.document = { activeElement: null, createElement: tag => new FakeNode(tag) };
globalThis.ResizeObserver = class {
  constructor(run) { this.run = run; }
  observe(node) { node.resized = this.run; }
};
const { createApproval } = await import("../../companion/dashboard/static/world/approval.js");

async function open(t, over = {}, { onMissed, reply } = {}) {
  t.mock.timers.enable({ apis: ["setTimeout"] });
  const h = { posts: [], prompt: { alert: "Bash: ls", prompt_id: "p1", ...over } };
  h.card = createApproval({
    onSettled() {}, onMissed,
    call: async (path, { method, body }) => {
      if (method === "POST") h.posts.push(body);
      if (method === "POST" && reply) return reply;
      return { ok: true, status: 200, data: method === "POST" ? { ok: true, decision: body.decision } : [
        { id: "s1", status: "permission", alert_cut: false, can_approve: true, tool_label: "Claude Code", ...h.prompt },
      ] };
    },
  });
  [h.title, h.text, h.actions, h.status] = h.card.root.children;
  [h.approve, h.deny] = h.actions.children;
  h.poll = async () => {
    h.card.sync({ id: "s1", state: "permission" });
    await new Promise(resolve => setImmediate(resolve));
  };
  h.wait = () => t.mock.timers.tick(ARM_DELAY_MS);
  await h.poll();
  return h;
}

test("the request is written as text, and only when it changes", async t => {
  const h = await open(t, { alert: "<img src=x onerror=alert(1)>\nline two" });
  assert.equal(h.text.textContent, "<img src=x onerror=alert(1)>\nline two");
  h.wait();
  const nodes = [h.title, h.text, h.status, h.approve, h.deny];
  const writes = () => nodes.map(n => n.writes);
  const before = writes();
  await h.poll();
  assert.deepEqual(writes(), before);
  h.card.close();
  assert.equal(h.text.textContent, "");
  assert.equal(h.card.root.hidden, true);
});

test("Approve opens only once the end of a long request was on screen", async t => {
  const h = await open(t);
  h.text.scrollHeight = 500;
  h.prompt = { alert: "long", prompt_id: "p2" };
  await h.poll();
  h.wait();
  assert.ok(h.approve.disabled && !h.deny.disabled);
  h.text.scrollTop = 400;
  h.text.fire("scroll");
  assert.ok(!h.approve.disabled);
});

test("a card that is not on the page yet counts as unread", async t => {
  const h = await open(t);
  h.text.clientHeight = h.text.scrollHeight = 0;
  h.prompt = { alert: "other", prompt_id: "p2" };
  await h.poll();
  h.wait();
  assert.ok(h.approve.disabled);
  h.text.clientHeight = h.text.scrollHeight = 40;
  h.text.resized();
  assert.ok(!h.approve.disabled);
});

test("a press held while the request changed does not answer the new one", async t => {
  const h = await open(t);
  h.wait();
  h.approve.fire("pointerdown");
  h.prompt = { alert: "Bash: rm", prompt_id: "p2" };
  await h.poll();
  h.wait();
  h.approve.fire("click", { detail: 1 });
  assert.deepEqual(h.posts, []);
  h.approve.fire("pointerdown");
  h.approve.fire("click", { detail: 1 });
  assert.deepEqual(h.posts, [{ decision: "allow", prompt_id: "p2" }]);
});

test("focus leaves the buttons when the request changes, and never lands on them", async t => {
  const h = await open(t);
  h.wait();
  assert.notEqual(document.activeElement, h.approve);
  h.approve.focus();
  await h.poll();
  assert.equal(document.activeElement, h.approve);
  h.prompt = { alert: "Bash: rm", prompt_id: "p2" };
  await h.poll();
  assert.equal(document.activeElement, h.text);
  h.wait();
  assert.equal(document.activeElement, h.text);
});

test("a press held while the card moved does not answer, a new one does", async t => {
  const h = await open(t);
  h.wait();
  h.approve.fire("pointerdown");
  h.card.settle();
  assert.ok(h.approve.disabled && h.deny.disabled);
  assert.equal(h.text.textContent, "Bash: ls");
  h.wait();
  assert.ok(!h.approve.disabled && !h.deny.disabled);
  h.approve.fire("click", { detail: 1 });
  assert.deepEqual(h.posts, []);
  h.approve.fire("pointerdown");
  h.approve.fire("click", { detail: 1 });
  assert.deepEqual(h.posts, [{ decision: "allow", prompt_id: "p1" }]);
});

test("each move starts the rest over", async t => {
  const h = await open(t);
  h.wait();
  h.card.settle();
  t.mock.timers.tick(ARM_DELAY_MS - 1);
  h.card.settle();
  t.mock.timers.tick(ARM_DELAY_MS - 1);
  assert.ok(h.approve.disabled && h.deny.disabled);
  t.mock.timers.tick(1);
  assert.ok(!h.approve.disabled && !h.deny.disabled);
});

test("a press that starts while the buttons rest does not answer once they work", async t => {
  const h = await open(t);
  h.wait();
  h.card.settle();
  h.approve.fire("pointerdown");
  h.wait();
  h.approve.fire("click", { detail: 1 });
  assert.deepEqual(h.posts, []);
});

test("a moved card puts focus on the text and never hands it back to a button", async t => {
  const h = await open(t);
  h.wait();
  h.approve.focus();
  h.card.settle();
  assert.equal(document.activeElement, h.text);
  h.wait();
  assert.equal(document.activeElement, h.text);
  h.approve.fire("click", { detail: 0 });
  assert.deepEqual(h.posts, [{ decision: "allow", prompt_id: "p1" }]);
});

test("a move leaves focus elsewhere alone", async t => {
  const h = await open(t);
  h.wait();
  const elsewhere = document.createElement("button");
  elsewhere.focus();
  h.card.settle();
  assert.equal(document.activeElement, elsewhere);
});

test("the card passes a missed answer on", async t => {
  const missed = [];
  const h = await open(t, {}, { onMissed: m => missed.push(m), reply: { ok: false, status: 404, data: null } });
  h.wait();
  h.deny.fire("click", { detail: 0 });
  h.card.close();
  await new Promise(resolve => setImmediate(resolve));
  assert.deepEqual(missed, [{ sessionId: "s1", message: "Your denial was not used, because the session has ended." }]);
});

test("the keyboard can answer", async t => {
  const h = await open(t);
  h.wait();
  h.deny.fire("click", { detail: 0 });
  assert.deepEqual(h.posts, [{ decision: "deny", prompt_id: "p1" }]);
});
