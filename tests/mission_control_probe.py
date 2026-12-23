"""Drives the real Mission Control page and checks when it lets you approve.

Not collected by pytest: test_approval_gate.py runs it in a process of its own,
with Qt's offscreen platform, so no window appears. There is no server behind
the page. Snapshots are handed to it and its requests are written down, which
keeps this off the machine's real sessions and databases."""

import json
import os
from pathlib import Path
import sys
import time
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("QTWEBENGINE_CHROMIUM_FLAGS", "--disable-gpu")

from PySide6.QtCore import QEventLoop, QPoint, Qt, QTimer, QUrl
from PySide6.QtTest import QTest
from PySide6.QtWebEngineCore import QWebEngineScript
from PySide6.QtWebEngineWidgets import QWebEngineView
from PySide6.QtWidgets import QApplication

PAGE = Path(__file__).resolve().parent.parent / "companion" / "dashboard" / "static" / "index.html"
LONG = "\n".join(f"line {i}" for i in range(400))
WAIT_SECONDS = 5

STUBS = """
window.posts = [];
window.fetch = async (path, options = {}) => {
  if (options.method === "POST") window.posts.push([path, options.body ? JSON.parse(options.body) : null]);
  return { ok: true, json: async () => ({ ok: true }) };
};
window.EventSource = class { constructor() { window.stream = this; } };
"""


def session(session_id="s1", **over):
    return {
        "id": session_id, "project": "widget", "tool": "claude", "tool_label": "Claude Code", "status": "permission",
        "task": "", "current_tool": "", "current_tool_detail": "", "model": "", "context_label": "",
        "turn_started_at": 0, "alert": "Bash\nls", "alert_cut": False, "cut_notice": "", "asks_in_terminal": True,
        "prompt_id": f"prompt-{session_id}", "can_approve": True, **over,
    }


class Page:
    def __init__(self, tab="radar"):
        self.view = QWebEngineView()
        script = QWebEngineScript()
        script.setSourceCode(STUBS)
        script.setInjectionPoint(QWebEngineScript.DocumentCreation)
        script.setWorldId(QWebEngineScript.MainWorld)
        self.view.page().scripts().insert(script)
        self.view.resize(1100, 700)
        self.view.show()
        self.view.setHtml(PAGE.read_text(encoding="utf-8"), QUrl("http://127.0.0.1:1/"))
        self.until("typeof renderSessions === 'function' && !!window.stream")
        self.show_tab(tab)

    def js(self, code):
        loop, found = QEventLoop(), []
        self.view.page().runJavaScript(f"JSON.stringify((() => {{ return {code}; }})() ?? null)",
                                       lambda text: (found.append(text), loop.quit()))
        QTimer.singleShot(WAIT_SECONDS * 1000, loop.quit)
        loop.exec()
        assert found, f"no answer from the page: {code}"
        assert found[0], f"error in the page: {code}"
        return json.loads(found[0])

    def until(self, code):
        end = time.monotonic() + WAIT_SECONDS
        while not self.js(code):
            assert time.monotonic() < end, f"never became true: {code}"
            QTest.qWait(20)

    def show_tab(self, tab):
        self.js(f"document.querySelector('nav button[data-view={tab}]').click()")
        QTest.qWait(50)

    def push(self, *sessions):
        """What the event stream sends every second."""
        data = json.dumps({"time": 0, "vitals": {}, "sessions": sessions})
        self.js(f"(renderSessions(({data}).sessions), 1)")
        QTest.qWait(120)

    def buttons(self, session_id="s1"):
        return self.js(
            f"Object.fromEntries([...document.querySelectorAll('#sessionList button')]"
            f".filter(b => b.dataset.id === '{session_id}' && b.offsetHeight)"
            f".map(b => [b.textContent.trim(), !b.disabled]))")

    def text(self):
        return self.js("document.getElementById('sessionList').innerText")

    def scroll(self, top, index=0):
        self.js(f"(document.querySelectorAll('.alert')[{index}].scrollTop = {top}, 1)")
        QTest.qWait(120)

    def click(self, selector):
        x, y = self.js(f"(r => [r.x + r.width / 2, r.y + r.height / 2])"
                       f"(document.querySelector('{selector}').getBoundingClientRect())")
        QTest.mouseClick(self.view.focusProxy(), Qt.LeftButton, Qt.NoModifier, QPoint(int(x), int(y)))
        QTest.qWait(120)

    def key(self, key, modifier=Qt.NoModifier):
        QTest.keyClick(self.view.focusProxy(), key, modifier)
        QTest.qWait(150)

    def answers(self):
        return self.js("window.posts.filter(p => p[0].endsWith('/permission'))"
                       ".map(p => [p[0].split('/')[3], p[1].decision, p[1].prompt_id])")

    def focused(self):
        return self.js("(e => e.classList.contains('alert') ? 'text' : e.dataset?.decision || e.tagName)(document.activeElement)")


BOTH = {"Approve": True, "Deny": True}
DENY_ONLY = {"Approve": False, "Deny": True}
HINT = "Scroll to the end to approve it."


def check_short_request_is_read_once_shown():
    page = Page(tab="medical")
    page.push(session())
    # Behind another tab it has no height, which must not count as "it fits".
    assert page.js("document.querySelector('.approve').disabled")
    page.show_tab("radar")  # and no snapshot after it
    assert page.buttons() == BOTH
    assert HINT not in page.text()
    page.click(".approve")
    assert page.answers() == [["s1", "allow", "prompt-s1"]]


def check_long_request_waits_for_its_end():
    page = Page()
    page.push(session(alert=LONG))
    assert page.buttons() == DENY_ONLY
    assert HINT in page.text()
    page.click(".approve")
    page.js("(decide(document.querySelector('.approve')), 1)")
    assert page.answers() == []
    page.scroll(500)
    assert page.buttons() == DENY_ONLY
    page.scroll(1e6)
    assert page.buttons() == BOTH
    assert HINT not in page.text()
    page.click(".approve")
    assert page.answers() == [["s1", "allow", "prompt-s1"]]


def check_deny_never_waits():
    page = Page()
    page.push(session(alert=LONG))
    page.click(".deny")
    assert page.answers() == [["s1", "deny", "prompt-s1"]]


def check_rebuilds_keep_reading_focus_and_scroll():
    page = Page()
    others = lambda n: session("s2", status="running", current_tool="Bash", current_tool_detail=f"step {n}")
    page.push(session(alert=LONG), others(1))
    page.click(".alert")
    assert page.focused() == "text"
    page.scroll(500)
    page.push(session(alert=LONG), others(2))
    assert page.js("document.querySelector('.alert').scrollTop") == 500
    assert page.focused() == "text"
    assert page.buttons() == DENY_ONLY

    page.scroll(1e6)
    page.scroll(100)
    page.push(others(3), session(alert=LONG))
    assert page.buttons() == BOTH
    assert page.js("document.querySelector('.alert').scrollTop") == 100
    for decision in ("allow", "deny"):
        page.js(f"(document.querySelector('[data-decision={decision}]').focus(), 1)")
        page.push(session(alert=LONG), others(4 + len(decision)))
        assert page.focused() == decision
    assert page.answers() == []


def check_a_changed_prompt_starts_over():
    for change in ({"prompt_id": "another"}, {"alert": LONG + "\nrm -rf ~/x"}):
        page = Page()
        page.push(session(alert=LONG))
        page.scroll(1e6)
        assert page.buttons() == BOTH
        page.js("(document.querySelector('.approve').focus(), 1)")
        page.push(session(**{"alert": LONG, **change}))
        assert page.buttons() == DENY_ONLY
        assert page.js("document.querySelector('.alert').scrollTop") == 0
        # Enter must not land on the new request's button.
        assert page.focused() == "BODY"


def check_cut_text_offers_no_approval():
    for tool, terminal, offered in (("claude", True, ["Deny", "Focus terminal"]), ("antigravity", False, ["Deny"])):
        page = Page()
        page.push(session(tool=tool, asks_in_terminal=terminal, alert_cut=True, cut_notice="Why <b>not</b>."))
        assert page.buttons() == dict.fromkeys(offered, True)
        assert "Why <b>not</b>." in page.text()
        page.click(".deny")
        assert page.answers() == [["s1", "deny", "prompt-s1"]]
    # Anything but a clear "whole" counts as cut.
    for odd in (None, "no", 0):
        page.push(session(alert_cut=odd))
        assert "Approve" not in page.buttons()


def check_a_request_below_the_fold_was_not_read():
    page = Page()
    rows = [session(f"s{i}", alert="Bash\n" + "\n".join("abcdefgh")) for i in range(9)]
    page.push(*rows)
    assert page.buttons("s0") == BOTH
    assert page.buttons("s8") == DENY_ONLY
    page.js("(window.scrollTo(0, 1e6), 1)")
    QTest.qWait(150)
    assert page.buttons("s8") == BOTH


def check_a_smaller_window_does_not_count_as_reading():
    page = Page()
    page.view.resize(1100, 260)
    QTest.qWait(200)
    page.push(session(alert="\n".join("abcdefghijkl")))
    assert page.buttons() == DENY_ONLY
    page.view.resize(1100, 900)
    QTest.qWait(300)
    assert page.buttons() == BOTH


def check_the_keyboard_can_scroll_and_then_approve():
    page = Page()
    page.push(session(alert=LONG))
    page.click(".alert")
    assert page.focused() == "text"
    page.key(Qt.Key_Tab)
    assert page.focused() == "deny"
    page.key(Qt.Key_Backtab, Qt.ShiftModifier)
    page.key(Qt.Key_Return)
    assert page.answers() == []
    page.key(Qt.Key_End)
    page.until("!document.querySelector('.approve').disabled")
    page.key(Qt.Key_Tab)
    assert page.focused() == "allow"
    page.key(Qt.Key_Return)
    assert page.answers() == [["s1", "allow", "prompt-s1"]]


def main():
    app = QApplication(sys.argv[:1])
    app.setQuitOnLastWindowClosed(False)
    wanted = sys.argv[1:]
    failed = 0
    for name, check in list(globals().items()):
        if not name.startswith("check_") or (wanted and name not in wanted):
            continue
        try:
            check()
            print("ok  ", name)
        except Exception:
            failed += 1
            print("FAIL", name)
            traceback.print_exc(file=sys.stdout)
    sys.stdout.flush()
    # Skips Chromium's slow teardown; nothing here needs saving.
    os._exit(1 if failed else 0)


if __name__ == "__main__":
    main()
