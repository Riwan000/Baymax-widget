import assert from "node:assert/strict";
import test from "node:test";

import {
  firstBlocked, groupAgents, sessionToOpen, settleOrder, sinceText,
} from "../../companion/dashboard/static/world/panel-state.js";

const session = (id, state, startedAt = 0) => ({ id, state, startedAt });
const project = (id, state, sessions, slot = 0) => ({ id, name: id, state, slot, lastUsedAt: 0, sessions });

test("projects needing approval come first, and empty ones are left out", () => {
  const groups = groupAgents([
    project("quiet", "idle", [session("a", "idle")], 0),
    project("empty", "offline", [], 1),
    project("busy", "running", [session("b", "running")], 2),
    project("stuck", "permission", [session("c", "running"), session("d", "permission")], 3),
    project("plaza", "running", [session("e", "running")], null),
  ]);
  assert.deepEqual(groups.map(g => g.id), ["stuck", "busy", "plaza", "quiet"]);
  assert.deepEqual(groups[0].sessions.map(s => s.id), ["d", "c"]);
});

test("switching between kinds of work does not reshuffle the list", () => {
  const order = (first, second) => groupAgents([
    project("one", first, [session("a", first, 1), session("b", second, 2)], 0),
    project("two", second, [session("c", second)], 1),
  ]).map(g => [g.id, g.sessions.map(s => s.id)]);
  assert.deepEqual(order("running", "editing"), order("thinking", "running"));
  assert.deepEqual(order("running", "editing"), order("done", "thinking"));
});

test("nothing moves while the panel is in use", () => {
  assert.deepEqual(settleOrder(["a", "b", "c"], ["new", "c", "a"], true), ["a", "c", "new"]);
  assert.deepEqual(settleOrder(["a", "b", "c"], ["new", "c", "a"], false), ["new", "c", "a"]);
});

test("a click opens the blocked session, or the only one, and otherwise none", () => {
  assert.equal(sessionToOpen(project("p", "permission", [session("a", "running"), session("b", "permission")])), "b");
  assert.equal(sessionToOpen(project("p", "idle", [session("a", "idle")])), "a");
  assert.equal(sessionToOpen(project("p", "running", [session("a", "running"), session("b", "idle")])), null);
  assert.equal(sessionToOpen(project("p", "offline", [])), null);
});

test("the header's button leads to a session waiting for approval", () => {
  assert.equal(firstBlocked([project("p", "running", [session("a", "running")])]), null);
  assert.deepEqual(
    firstBlocked([project("p", "running", [session("a", "running")]), project("q", "permission", [session("b", "permission")], null)]),
    { project: "q", session: "b" },
  );
});

test("times read naturally, including a clock that is slightly ahead", () => {
  const now = 1_000_000;
  assert.equal(sinceText(now + 5, now), "just now");
  assert.equal(sinceText(now - 300, now), "5 min ago");
  assert.equal(sinceText(now - 7300, now), "2 h ago");
  assert.equal(sinceText(now - 200_000, now), "2 d ago");
  assert.equal(sinceText(0, now), "");
});
