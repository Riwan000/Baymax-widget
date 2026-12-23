// Decides what the approve/deny card shows and when a click counts. No DOM, so
// every race can be tested in Node.
//
// Approving runs a command on this PC. One rule sits behind everything here: an
// answer may only ever go to the exact text that was on screen when the user
// clicked. Whenever that is in doubt, there is no Approve.

// Long enough that a click already on its way when the text changed is over
// before the buttons work again; short enough not to eat into the 20 seconds
// the hook waits for an answer.
export const ARM_DELAY_MS = 1000;

const READ_IT = "Read the request before you answer.";
const NEW_REQUEST = "This is a new request. Read it before you answer.";
const NOT_USED = "Your answer was not used.";
const NO_CONTACT = "No contact with Rafiq.";
const IN_TERMINAL = "Answer this one in the terminal.";
const SENT = { allow: "Approval sent.", deny: "Denial sent." };

// Anything that draws nothing, draws like a space, or changes the order of the
// text around it. Left alone, such characters let a command read as a different
// one. Plain space, tab and line break are the only blanks shown as blanks.
const DECEPTIVE = /(?![ \t\n])[\p{Cc}\p{Cf}\p{Cs}\p{Co}\p{Cn}\p{Z}\p{Me}\p{Default_Ignorable_Code_Point}\u2800\uFFFC]/gu;
// Accents beyond the third on a letter, or on no letter at all. Piled up they
// are drawn over the lines above and below. The Claude Code hook is stricter;
// this is for agents whose text doesn't come from it.
const STRAY_MARKS = /((?<=[\p{L}\p{Mc}])\p{Mn}{1,3})?(\p{Mn}*)/gu;

const spell = text => Array.from(
  text, char => `⟨U+${char.codePointAt(0).toString(16).toUpperCase().padStart(4, "0")}⟩`,
).join("");

export const showHidden = text => text.replace(/\r\n/g, "\n")
  .replace(DECEPTIVE, spell)
  .replace(STRAY_MARKS, (_, kept = "", stray) => kept + spell(stray));

// One /api/sessions entry as a prompt. Each check is strict, so a missing or
// odd field takes Approve away instead of letting it through.
export function readPrompt(entry) {
  const text = typeof entry.alert === "string" && entry.alert.trim() ? entry.alert : "";
  const promptId = typeof entry.prompt_id === "string" ? entry.prompt_id : "";
  const answerable = entry.can_approve === true && promptId !== "";
  let blocker = "";
  if (!answerable) blocker = IN_TERMINAL;
  else if (!text) blocker = "The text of this request is missing, so it can't be approved here.";
  else if (entry.alert_cut !== false) {
    // The server's own words, because they also say where else it can be answered, if anywhere.
    const notice = typeof entry.cut_notice === "string" ? entry.cut_notice : "";
    blocker = notice || "Only part of this request can be shown, so it can't be approved here.";
  }
  return {
    // The text is part of the identity: should it ever change under the same
    // prompt id, that is a new prompt to the reader.
    key: JSON.stringify([promptId, text, blocker]),
    promptId, text, answerable, blocker,
    label: typeof entry.tool_label === "string" ? entry.tool_label : "",
  };
}

// What to say when an answer was not accepted. `final` means the same prompt
// can't be answered again, so its buttons go away.
export function describeFailure({ status, data }) {
  const detail = typeof data?.detail === "string" ? data.detail : "";
  if (status === 0) {
    // The request may have arrived and only the reply been lost.
    return { final: false, text: `${NO_CONTACT} Your answer may not have arrived.` };
  }
  if (status === 409) {
    if (detail.includes("EXPIRED")) return { final: true, text: `Too late: the agent stopped waiting. ${NOT_USED}` };
    if (/terminal/i.test(detail)) return { final: true, text: `${NOT_USED} ${IN_TERMINAL}` };
    return { final: true, text: `The request changed before your answer arrived. ${NOT_USED}` };
  }
  if (status === 404) return { final: true, text: `This session has ended. ${NOT_USED}` };
  if (status === 401 || status === 403) return { final: false, text: `This page is out of date. ${NOT_USED} Reload it.` };
  if (status >= 500) return { final: false, text: "Rafiq couldn't deliver your answer. Check the agent before trying again." };
  return { final: false, text: "Rafiq didn't confirm your answer. Check the agent before trying again." };
}

// The same for an answer whose card is gone. It is read somewhere else, maybe
// next to another request, so it names the answer and never says "this one".
export function describeMissed(decision, { status, data }) {
  const answer = decision === "allow" ? "approval" : "denial";
  const detail = typeof data?.detail === "string" ? data.detail : "";
  const notUsed = `Your ${answer} was not used`;
  if (status === 409) {
    if (/EXPIRED|terminal/i.test(detail)) return `${notUsed}. Answer in the terminal.`;
    return `${notUsed}, because the request had changed. Check the agent.`;
  }
  if (status === 404) return `${notUsed}, because the session has ended.`;
  if (status === 401 || status === 403) return `${notUsed}, because this page is out of date. Reload it.`;
  // Everything else may have reached the agent. Calling it unused would be a
  // guess, and a wrong one hides a command that is already running.
  const reason = status === 0 ? NO_CONTACT : "Rafiq didn't confirm your answer.";
  return `${reason} It is unknown whether your ${answer} was used. Check the agent.`;
}

const HIDDEN = {
  hidden: true, key: "", title: "", text: "", status: "",
  approve: { shown: false, enabled: false }, deny: { shown: false, enabled: false },
};

const newVisit = id => ({
  id, waiting: false, prompt: null, message: "", lost: "", armed: false, read: false,
  // Prompts already answered. A poll that started before the answer can still
  // list one, and must not bring its buttons back.
  spent: new Set(), refused: "", sending: null, issued: 0, applied: 0, timer: 0,
});

function statusOf(visit) {
  const { prompt } = visit;
  if (visit.sending) return "Sending your answer…";
  if (!prompt) return visit.message || visit.lost || "Loading the request…";
  const open = !visit.spent.has(prompt.promptId);
  const scroll = open && !prompt.blocker && !visit.read && "Scroll to the end to approve it.";
  return [visit.message, visit.lost, open && prompt.blocker, scroll].filter(Boolean).join(" ");
}

function viewOf(visit) {
  if (!visit?.waiting) return HIDDEN;
  const { prompt } = visit;
  const shown = Boolean(prompt?.answerable) && !visit.spent.has(prompt.promptId);
  const enabled = shown && visit.armed && !visit.sending && !visit.lost;
  const approvable = shown && !prompt.blocker;
  return {
    hidden: false,
    key: prompt?.key ?? "",
    title: prompt?.label ? `${showHidden(prompt.label)} asks for approval` : "Approval needed",
    text: prompt ? showHidden(prompt.text) : "",
    status: statusOf(visit),
    approve: { shown: approvable, enabled: approvable && enabled && visit.read },
    deny: { shown, enabled },
  };
}

// call(path, { method, body }) resolves to { ok, status, data }.
// onChange(view) is told every time the view may have changed.
// onMissed({ sessionId, message }) is told about an answer that was not
// accepted when the card can no longer say so itself.
export function createApprovalLogic({
  call, onSettled, onChange, onMissed = () => {},
  setTimer = (run, ms) => setTimeout(run, ms), clearTimer = timer => clearTimeout(timer),
}) {
  // One visit is one session's stay in the card. Every late response compares
  // against it, so none can touch a closed card or another session's.
  let visit = null;

  const emit = () => onChange(viewOf(visit));

  async function contact(path, options) {
    try {
      return await call(path, options);
    } catch {
      // Without this a rejected call would leave "Sending…" up for good.
      return { ok: false, status: 0, data: null };
    }
  }

  function arm(current) {
    clearTimer(current.timer);
    current.armed = false;
    current.timer = setTimer(() => {
      if (visit !== current) return;
      current.armed = true;
      emit();
    }, ARM_DELAY_MS);
  }

  function show(current, next) {
    const previous = current.prompt;
    if (previous?.key === next.key) return;
    const unused = previous && previous.promptId === current.refused && NOT_USED;
    // When only the hook gave up, the request itself is still the same one.
    const isNew = previous && (next.answerable || next.text !== previous.text);
    const intro = isNew ? NEW_REQUEST : next.answerable && READ_IT;
    current.message = [unused, intro].filter(Boolean).join(" ");
    current.prompt = next;
    current.read = false;
    arm(current);
  }

  function apply(current, result) {
    if (!result.ok || !Array.isArray(result.data)) {
      current.lost = result.status === 0 ? NO_CONTACT : "Rafiq couldn't load this request.";
      return;
    }
    current.lost = "";
    const entry = result.data.find(s => s?.id === current.id);
    if (entry?.status === "permission") {
      show(current, readPrompt(entry));
      return;
    }
    const answered = current.prompt && current.spent.has(current.prompt.promptId);
    if (current.prompt && !answered) current.message = "";
    current.prompt = null;
    current.message ||= "This request is no longer waiting.";
  }

  async function load(current) {
    current.issued += 1;
    const turn = current.issued;
    const result = await contact("/api/sessions", { method: "GET" });
    // Older than what is already on screen: it would bring back a past prompt.
    if (visit !== current || turn <= current.applied) return;
    current.applied = turn;
    apply(current, result);
    emit();
  }

  function finish(current, sent, result) {
    const accepted = result.ok && result.data?.ok === true && result.data.decision === sent.decision;
    if (visit !== current) {
      // The card belongs to something else by now, but the user still believes
      // the answer was passed on.
      if (accepted) onSettled();
      else onMissed({ sessionId: current.id, message: describeMissed(sent.decision, result) });
      return;
    }
    if (current.sending !== sent) return;
    current.sending = null;
    const replaced = current.prompt !== null && current.prompt.key !== sent.key;
    const failure = accepted ? null : describeFailure(result);
    if (accepted || failure.final) current.spent.add(sent.promptId);
    if (failure?.final) current.refused = sent.promptId;
    current.message = accepted ? SENT[sent.decision] : failure.text;
    if (replaced) current.message += ` ${NEW_REQUEST}`;
    // Also after a failure: the second half of a double click must not become
    // a second answer.
    arm(current);
    emit();
    if (accepted) onSettled();
    else if (current.waiting) load(current);
  }

  function close() {
    if (visit) clearTimer(visit.timer);
    visit = null;
    emit();
  }

  function sync(session) {
    if (!session?.id) {
      close();
      return;
    }
    if (visit?.id !== session.id) {
      if (visit) clearTimer(visit.timer);
      visit = newVisit(session.id);
    }
    visit.waiting = session.state === "permission";
    if (!visit.waiting) {
      clearTimer(visit.timer);
      // `applied` moves up so that loads still on their way are ignored too.
      Object.assign(visit, { prompt: null, message: "", lost: "", armed: false, applied: visit.issued });
      emit();
      return;
    }
    emit();
    load(visit);
  }

  // `key` is the view the click landed on, not whatever is current by now.
  async function decide(decision, key) {
    const current = visit;
    const view = viewOf(current);
    const button = { allow: view.approve, deny: view.deny }[decision];
    if (!button?.enabled || key !== view.key) return;
    const sent = { decision, key, promptId: current.prompt.promptId };
    current.sending = sent;
    emit();
    const result = await contact(`/api/sessions/${encodeURIComponent(current.id)}/permission`, {
      method: "POST", body: { decision, prompt_id: sent.promptId },
    });
    finish(current, sent, result);
  }

  function markRead(key) {
    if (!visit?.prompt || visit.prompt.key !== key || visit.read) return;
    visit.read = true;
    emit();
  }

  // The card moved on the page, so a click on its way to something else could
  // land on a button. Only `armed` is touched: whatever else keeps a button
  // off still does when the rest is over.
  function settle() {
    if (!visit?.prompt) return;
    arm(visit);
    emit();
  }

  return { sync, close, decide, markRead, settle };
}
