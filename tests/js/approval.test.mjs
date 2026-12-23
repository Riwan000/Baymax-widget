import assert from "node:assert/strict";
import test from "node:test";

import {
  ARM_DELAY_MS, createApprovalLogic, describeFailure, readPrompt,
} from "../../companion/dashboard/static/world/approval-state.js";

const entry = (over = {}) => ({
  id: "s1", status: "permission", alert: "Bash: ls", alert_cut: false, prompt_id: "p1",
  can_approve: true, tool_label: "Claude Code", ...over,
});
const waiting = (id = "s1") => ({ id, state: "permission" });
const ok = data => ({ ok: true, status: 200, data });
const fail = (status, detail = "") => ({ ok: false, status, data: status ? { detail } : null });
const accepted = decision => ok({ ok: true, decision });
const settle = () => new Promise(resolve => setImmediate(resolve));

// Every call stays open until the test answers it, in whatever order it likes.
function setup() {
  const calls = [];
  const timers = new Map();
  const h = { settled: 0, missed: [], view: null, calls, timers };
  const logic = createApprovalLogic({
    call: (path, options) => new Promise(resolve => calls.push({ path, ...options, resolve })),
    onSettled: () => { h.settled += 1; },
    onMissed: missed => h.missed.push(missed),
    onChange: view => { h.view = view; },
    setTimer: (run, ms) => {
      assert.equal(ms, ARM_DELAY_MS);
      const id = timers.size + 1;
      timers.set(id, run);
      return id;
    },
    clearTimer: id => timers.set(id, () => {}),
  });
  h.logic = logic;
  h.posts = () => calls.filter(c => c.method === "POST");
  h.loads = () => calls.filter(c => c.method === "GET");
  h.answer = async (call, result) => { call.resolve(result); await settle(); };
  h.poll = async (sessions, id) => {
    logic.sync(waiting(id));
    await h.answer(h.loads().at(-1), ok(sessions));
  };
  h.wait = () => { for (const [id, run] of [...timers]) { timers.set(id, () => {}); run(); } };
  h.read = () => logic.markRead(h.view.key);
  h.ready = async (over, id) => { await h.poll([entry(over)], id); h.wait(); h.read(); };
  h.click = decision => logic.decide(decision, h.view.key);
  return h;
}

test("an answer carries the prompt id of the text on screen", async () => {
  const h = setup();
  await h.poll([entry({ id: "other", prompt_id: "wrong", alert: "Bash: rm" }), entry()]);
  assert.equal(h.view.text, "Bash: ls");
  assert.equal(h.view.title, "Claude Code asks for approval");
  h.wait();
  h.read();
  h.click("allow");
  const [post] = h.posts();
  assert.equal(post.path, "/api/sessions/s1/permission");
  assert.deepEqual(post.body, { decision: "allow", prompt_id: "p1" });
  await h.answer(post, accepted("allow"));
  assert.equal(h.view.status, "Approval sent.");
  assert.equal(h.settled, 1);
});

test("buttons rest after a prompt appears or changes, and a late click misses", async () => {
  const h = setup();
  await h.poll([entry()]);
  h.read();
  assert.ok(!h.view.approve.enabled && !h.view.deny.enabled);
  h.wait();
  assert.ok(h.view.approve.enabled && h.view.deny.enabled);
  const old = h.view.key;
  await h.poll([entry({ prompt_id: "p2", alert: "Bash: rm -rf x" })]);
  assert.equal(h.view.text, "Bash: rm -rf x");
  assert.match(h.view.status, /new request/);
  assert.ok(!h.view.approve.enabled && !h.view.deny.enabled);
  h.wait();
  h.read();
  h.logic.decide("allow", old);
  assert.equal(h.posts().length, 0);
  h.click("allow");
  assert.equal(h.posts()[0].body.prompt_id, "p2");
});

test("other text under the same prompt id counts as a new prompt", async () => {
  const h = setup();
  await h.ready();
  await h.poll([entry({ alert: "Bash: rm" })]);
  assert.ok(!h.view.approve.enabled);
});

test("an unchanged prompt changes nothing and keeps the buttons working", async () => {
  const h = setup();
  await h.ready();
  const before = h.view;
  await h.poll([entry()]);
  assert.deepEqual(h.view, before);
});

test("a slow older reply cannot bring back a past prompt", async () => {
  const h = setup();
  h.logic.sync(waiting());
  h.logic.sync(waiting());
  const [older, newer] = h.loads();
  await h.answer(newer, ok([entry({ prompt_id: "p2", alert: "new" })]));
  await h.answer(older, ok([entry()]));
  assert.equal(h.view.text, "new");
});

test("replies for another session, a closed card or a finished wait are ignored", async () => {
  for (const leave of [
    h => h.logic.sync(waiting("s2")), h => h.logic.close(), h => h.logic.sync({ id: "s1", state: "running" }),
    h => h.logic.sync(null),
  ]) {
    const h = setup();
    h.logic.sync(waiting());
    leave(h);
    const before = h.view;
    await h.answer(h.loads()[0], ok([entry()]));
    assert.deepEqual(h.view, before);
    assert.equal(h.view.text, "");
  }
});

const LEAVE = [
  h => h.logic.close(), h => h.logic.sync(waiting("s2")), h => { h.logic.close(); h.logic.sync(waiting()); },
];

test("an answer accepted after the card moved on counts, but leaves the new card alone", async () => {
  for (const leave of LEAVE) {
    const h = setup();
    await h.ready();
    h.click("allow");
    leave(h);
    const before = h.view;
    await h.answer(h.posts()[0], accepted("allow"));
    assert.deepEqual(h.view, before);
    assert.equal(h.settled, 1);
    assert.deepEqual(h.missed, []);
  }
});

test("an answer that failed after the card moved on is reported outside it", async () => {
  for (const leave of LEAVE) {
    const h = setup();
    await h.ready();
    h.click("allow");
    leave(h);
    const before = h.view;
    await h.answer(h.posts()[0], fail(409, "could not deliver decision: EXPIRED: too late"));
    assert.deepEqual(h.view, before);
    assert.equal(h.settled, 0);
    assert.deepEqual(h.missed, [{ sessionId: "s1", message: "Your approval was not used. Answer in the terminal." }]);
  }
});

test("a failure the card can still show is not reported twice", async () => {
  const h = setup();
  await h.ready();
  h.click("allow");
  await h.answer(h.posts()[0], fail(404));
  assert.match(h.view.status, /not used/);
  assert.deepEqual(h.missed, []);
});

test("a moved card rests its buttons and keeps everything else", async () => {
  const h = setup();
  await h.ready();
  const before = h.view;
  h.logic.settle();
  assert.ok(!h.view.approve.enabled && !h.view.deny.enabled);
  assert.ok(h.view.approve.shown && h.view.deny.shown);
  assert.deepEqual([h.view.text, h.view.status, h.view.key], [before.text, before.status, before.key]);
  h.click("allow");
  h.click("deny");
  assert.equal(h.posts().length, 0);
  h.wait();
  assert.deepEqual(h.view, before);
});

test("a move never enables what was off for another reason", async () => {
  const approveOff = {
    unread: async h => { await h.poll([entry()]); h.wait(); },
    sending: async h => { await h.ready(); h.click("allow"); },
    spent: async h => { await h.ready(); h.click("allow"); await h.answer(h.posts()[0], accepted("allow")); h.wait(); },
    lost: async h => { await h.ready(); h.logic.sync(waiting()); await h.answer(h.loads().at(-1), fail(0)); },
    cut: async h => { await h.ready({ alert_cut: true }); },
  };
  for (const [name, reach] of Object.entries(approveOff)) {
    const h = setup();
    await reach(h);
    const before = h.view;
    h.logic.settle();
    assert.equal(h.view.status, before.status, name);
    h.wait();
    assert.deepEqual(h.view, before, name);
    assert.equal(h.view.approve.enabled, false, name);
  }
});

test("a move while sending does not lose the answer", async () => {
  const h = setup();
  await h.ready();
  h.click("allow");
  h.logic.settle();
  h.wait();
  h.click("deny");
  assert.equal(h.posts().length, 1);
  await h.answer(h.posts()[0], accepted("allow"));
  assert.equal(h.view.status, "Approval sent.");
  assert.equal(h.settled, 1);
});

test("a move without a prompt does nothing", async () => {
  for (const reach of [
    () => {}, h => h.logic.sync(waiting()), h => h.poll([]),
    async h => { await h.ready(); h.logic.sync({ id: "s1", state: "running" }); },
    async h => { await h.ready(); h.logic.close(); },
  ]) {
    const h = setup();
    await reach(h);
    const [before, timers] = [h.view, h.timers.size];
    h.logic.settle();
    assert.equal(h.view, before);
    assert.equal(h.timers.size, timers);
  }
});

test("nothing can be sent twice", async () => {
  const h = setup();
  await h.ready();
  h.click("allow");
  h.click("allow");
  h.click("deny");
  assert.equal(h.view.status, "Sending your answer…");
  await h.answer(h.posts()[0], accepted("allow"));
  // The next poll may still list the prompt that was just answered.
  await h.poll([entry()]);
  h.wait();
  h.click("deny");
  assert.equal(h.posts().length, 1);
  assert.equal(h.view.status, "Approval sent.");
  assert.ok(!h.view.approve.shown && !h.view.deny.shown);
});

test("a prompt that arrives while sending waits, and is not reported as answered", async () => {
  const h = setup();
  await h.ready();
  h.click("allow");
  await h.poll([entry({ prompt_id: "p2", alert: "second" })]);
  h.wait();
  h.read();
  assert.ok(!h.view.approve.enabled && !h.view.deny.enabled);
  await h.answer(h.posts()[0], accepted("allow"));
  assert.match(h.view.status, /new request/);
  assert.ok(h.view.approve.shown && !h.view.approve.enabled);
  h.wait();
  assert.ok(h.view.approve.enabled);
});

test("the session moving on while sending still counts the accepted answer", async () => {
  const h = setup();
  await h.ready();
  h.click("deny");
  h.logic.sync({ id: "s1", state: "running" });
  assert.ok(h.view.hidden);
  await h.answer(h.posts()[0], accepted("deny"));
  assert.equal(h.settled, 1);
  assert.ok(h.view.hidden);
});

test("a refused answer is reported even though the next prompt replaces it at once", async () => {
  const h = setup();
  await h.ready();
  h.click("allow");
  await h.answer(h.posts()[0], fail(409, "this prompt is no longer pending - refresh"));
  assert.match(h.view.status, /changed.*not used/);
  assert.ok(!h.view.approve.shown);
  await h.answer(h.loads().at(-1), ok([entry({ prompt_id: "p2", alert: "second" })]));
  assert.match(h.view.status, /not used.*new request/);
  assert.equal(h.settled, 0);
});

test("a prompt that timed out goes to the terminal", async () => {
  const h = setup();
  await h.ready();
  h.click("allow");
  await h.answer(h.posts()[0], fail(409, "could not deliver decision: EXPIRED: answer in the terminal"));
  assert.match(h.view.status, /Too late/);
  await h.answer(h.loads().at(-1), ok([entry({ prompt_id: "p2", can_approve: false })]));
  assert.equal(h.view.status, "Your answer was not used. Answer this one in the terminal.");
  assert.equal(h.view.text, "Bash: ls");
  assert.ok(!h.view.approve.shown && !h.view.deny.shown);
});

test("no failure looks like success, and none can be retried by a double click", async () => {
  const failures = [
    fail(409, "this prompt can only be answered in the terminal"), fail(409), fail(404), fail(401),
    fail(422), fail(502), fail(500), fail(0), ok(null), ok({ ok: false }), accepted("deny"),
  ];
  for (const result of failures) {
    const h = setup();
    await h.ready();
    h.click("allow");
    await h.answer(h.posts()[0], result);
    assert.ok(h.view.status, JSON.stringify(result));
    assert.doesNotMatch(h.view.status, /sent\./);
    assert.equal(h.settled, 0);
    h.click("allow");
    assert.equal(h.posts().length, 1);
  }
  assert.equal(describeFailure(fail(502)).final, false);
  assert.equal(describeFailure(fail(404)).final, true);
});

test("a call that rejects ends as no contact", async () => {
  const h = { views: [] };
  const logic = createApprovalLogic({
    call: async () => { throw new Error("offline"); }, onSettled() {}, onChange: view => h.views.push(view),
  });
  logic.sync(waiting());
  await settle();
  assert.equal(h.views.at(-1).status, "No contact with Rafiq.");
});

test("losing contact stops the buttons until the prompt is confirmed again", async () => {
  const h = setup();
  await h.ready();
  h.logic.sync(waiting());
  await h.answer(h.loads().at(-1), fail(0));
  assert.equal(h.view.text, "Bash: ls");
  assert.match(h.view.status, /No contact/);
  assert.ok(!h.view.approve.enabled && !h.view.deny.enabled);
  await h.poll([entry()]);
  assert.ok(h.view.approve.enabled);
});

test("a prompt that is gone leaves no buttons", async () => {
  for (const sessions of [[], [entry({ status: "running" })], [null]]) {
    const h = setup();
    await h.ready();
    await h.poll(sessions);
    assert.equal(h.view.text, "");
    assert.equal(h.view.status, "This request is no longer waiting.");
    assert.ok(!h.view.approve.shown && !h.view.deny.shown);
  }
});

test("Approve is missing whenever the request can't be fully shown or answered", async () => {
  const cases = [
    [{ alert: "" }, true], [{ alert: "  \n" }, true], [{ alert: undefined }, true], [{ alert: { a: 1 } }, true],
    [{ alert_cut: true }, true], [{ alert_cut: undefined }, true],
    [{ prompt_id: "" }, false], [{ prompt_id: undefined }, false],
    [{ can_approve: false }, false], [{ can_approve: "yes" }, false],
  ];
  for (const [over, canDeny] of cases) {
    const h = setup();
    await h.ready(over);
    assert.equal(h.view.approve.shown, false, JSON.stringify(over));
    assert.equal(h.view.deny.enabled, canDeny, JSON.stringify(over));
    h.click("allow");
    assert.equal(h.posts().length, 0);
  }
  assert.equal(readPrompt(entry({ can_approve: false })).blocker, "Answer this one in the terminal.");
  // The server knows where a cut request can be answered, if anywhere.
  const cut = { alert_cut: true, cut_notice: "With no answer, it is denied." };
  assert.equal(readPrompt(entry(cut)).blocker, "With no answer, it is denied.");
  for (const cut_notice of [undefined, "", 5]) {
    assert.match(readPrompt(entry({ alert_cut: true, cut_notice })).blocker, /can't be approved here/);
  }
  assert.equal(readPrompt(entry({ cut_notice: "stray" })).blocker, "");
});

test("Approve waits until the end of the request has been seen; Deny does not", async () => {
  const h = setup();
  await h.poll([entry()]);
  h.wait();
  assert.match(h.view.status, /Scroll to the end/);
  assert.ok(!h.view.approve.enabled && h.view.deny.enabled);
  h.logic.markRead("some other prompt");
  assert.ok(!h.view.approve.enabled);
  h.read();
  assert.ok(h.view.approve.enabled);
});

test("only allow and deny can be sent", async () => {
  const h = setup();
  await h.ready();
  for (const decision of ["always", "", undefined, "constructor"]) h.logic.decide(decision, h.view.key);
  assert.equal(h.posts().length, 0);
});
