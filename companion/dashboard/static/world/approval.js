// The approve/deny card: draws what approval-state.js decides, and hands it
// the clicks. The request is written by an agent, so it only ever goes on the
// page as text.
import { createApprovalLogic } from "./approval-state.js";

// Scroll positions are fractional on scaled displays, so "the end" is a range.
const END_SLACK_PX = 2;

function element(tag, className, attributes = {}) {
  const node = document.createElement(tag);
  node.className = className;
  for (const [name, value] of Object.entries(attributes)) node.setAttribute(name, value);
  return node;
}

// Writing a value that is already there still drops the reader's selection and
// makes a screen reader start over, and this runs on every poll.
function put(node, property, value) {
  if (node[property] !== value) node[property] = value;
}

export function createApproval({ call, onSettled, onMissed }) {
  const root = element("section", "approval", { "aria-label": "Approval request" });
  const title = element("div", "approval-title");
  // Focusable, because a long request must be scrollable from the keyboard.
  const text = element("div", "approval-text", {
    id: "approval-text", tabindex: "0", role: "region", "aria-label": "Request text",
  });
  const actions = element("div", "approval-actions");
  const approve = element("button", "approval-approve", { type: "button", "aria-describedby": "approval-text" });
  const deny = element("button", "approval-deny", { type: "button", "aria-describedby": "approval-text" });
  // Below the buttons, so a new message never moves them under the pointer.
  const status = element("div", "approval-status", { role: "status" });
  approve.textContent = "Approve";
  deny.textContent = "Deny";
  actions.append(approve, deny);
  root.append(title, text, actions, status);
  root.hidden = true;

  let shown = { key: "" };
  let pressed = null;

  function render(view) {
    shown = view;
    put(root, "hidden", view.hidden);
    put(title, "textContent", view.title);
    if (text.textContent !== view.text) {
      text.textContent = view.text;
      text.scrollTop = 0;
    }
    put(text, "hidden", !view.text);
    // Focus left on a button would answer the next request at the next Enter,
    // and a disabled button drops it to the top of the page.
    // The same goes for a card that only moved, though that can't misdirect a
    // key. A button that kept the focus would swallow Enter while it rests, and
    // handing the focus back afterwards could turn a Space meant to scroll the
    // text into an approval. So it stays on the text, one Tab from the buttons.
    const focused = [[approve, view.approve], [deny, view.deny]].find(([node]) => node === document.activeElement);
    if (focused && !focused[1].enabled) text.focus({ preventScroll: true });
    put(approve, "disabled", !view.approve.enabled);
    put(deny, "disabled", !view.deny.enabled);
    put(approve, "hidden", !view.approve.shown);
    put(deny, "hidden", !view.deny.shown);
    put(actions, "hidden", !view.deny.shown);
    put(status, "textContent", view.status);
    checkRead();
  }

  const logic = createApprovalLogic({ call, onSettled, onMissed, onChange: render });

  // Approve waits until the end of the request has been on screen. Otherwise a
  // long harmless start could hide what comes after it.
  function checkRead() {
    // No height means the card isn't on the page yet; nobody has read anything.
    if (!shown.key || text.clientHeight === 0) return;
    if (text.scrollTop + text.clientHeight >= text.scrollHeight - END_SLACK_PX) logic.markRead(shown.key);
  }
  text.addEventListener("scroll", checkRead, { passive: true });
  new ResizeObserver(checkRead).observe(text);

  for (const [node, decision] of [[approve, "allow"], [deny, "deny"]]) {
    node.addEventListener("pointerdown", () => {
      // Pressing a resting button doesn't count, however long it is held.
      pressed = node.disabled ? null : shown.key;
    });
    node.addEventListener("click", event => {
      // A press held while the request changed ends as a click on the new one,
      // and one held while the card moved may have been meant for elsewhere.
      // detail is 0 for the keyboard, which has no press to compare.
      if (event.detail > 0 && pressed !== shown.key) return;
      logic.decide(decision, shown.key);
    });
  }

  // For when the card has moved under the pointer.
  function settle() {
    pressed = null;
    logic.settle();
  }

  return { root, sync: logic.sync, close: logic.close, settle };
}
