"""Checks the permission popup on whatever screens Qt's offscreen platform has.

Not collected by pytest: test_approval_gate.py runs it once per screen layout,
because Qt reads those when it starts. Too wide a card once kept Allow off for
good, with a hint to scroll where there was nothing to scroll."""

import os
from pathlib import Path
import sys
import traceback

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
# The offscreen platform has no fonts of its own, and boxes measure wrong.
os.environ.setdefault("QT_QPA_FONTDIR", "C:/Windows/Fonts")

from PySide6.QtCore import QPoint
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication, QLabel, QPushButton

import status_store
import ui.permission_popup as popup

SHORT = "Bash\nls"
WIDE = "Bash\n" + "x" * 700
LONG = "\n".join(f"line {i} " + "y" * 90 for i in range(200))
NAMES = ("widget", "customer-data-platform-ingestion-pipeline-service-terraform-modules", "p" * 130, "a b " * 40, "W" * 110)
pending = []


def ask(session_id, text=SHORT, project="widget", **over):
    fields = dict(
        session_id=session_id, project=project, cwd="", task="", status="permission", display_status="permission",
        started_at=1.0, updated_at=2.0, tool="claude", alert_full=text, alert_cut=False,
        alert_choices=["allow", "always", "deny"], perm_request_id=session_id.encode().hex().ljust(32, "0"),
    )
    return status_store.Session(**{**fields, **over})


def open_popup(*sessions):
    popup._read_prompts.clear()
    pending[:] = sessions
    window = popup.PermissionPopup(list(sessions))
    window._refresh_timer.stop()
    screen = QApplication.primaryScreen().geometry()
    window.position_above(screen.width() - 200, screen.height() - 120)
    window.show()
    QTest.qWait(40)
    # Measuring again every second must not disturb what is on screen.
    window._auto_refresh()
    QTest.qWait(20)
    return window


def shut(window):
    window.close()
    window.deleteLater()
    QTest.qWait(1)


def approvals(card):
    return [btn.isEnabled() for token, btn in card._choice_buttons if token != "deny"]


def check_fits(window):
    """Nothing is cut off at the side, and every button can be brought up."""
    area = QApplication.primaryScreen().availableGeometry()
    assert area.contains(window.frameGeometry()), (area, window.frameGeometry())
    seen = window._card_list.viewport().width()
    for card in window._cards.values():
        text = card._text_view
        assert text.document().textWidth() <= text.viewport().width(), "lines run on under the scrollbar"
        assert card.width() <= seen, f"card {card.width()} in a list of {seen}"
        for part in card.findChildren(QPushButton) + card.findChildren(QLabel) + [card._text_view]:
            if part.isVisible():
                right = part.mapTo(card, QPoint(part.width(), 0)).x()
                assert right <= card.width(), (type(part).__name__, right, card.width())
        for label in card.findChildren(QLabel):
            if label.isVisible() and label.wordWrap():
                assert label.height() >= label.heightForWidth(label.width()), label.text()
        for button in card._buttons:
            assert button.width() >= button.minimumSizeHint().width(), button.text()
            window._card_list.ensureWidgetVisible(button)
            QTest.qWait(5)
            assert button.visibleRegion().boundingRect() == button.rect(), button.text()


def read(window, card):
    bar = card._text_view.verticalScrollBar()
    bar.setValue(bar.maximum())
    window._card_list.ensureWidgetVisible(card._text_view)
    outer = window._card_list.verticalScrollBar()
    for value in range(outer.value(), outer.maximum() + 41, 40):
        QTest.qWait(10)
        if all(approvals(card)):
            return
        outer.setValue(value)


def check_short_requests_need_no_scrolling():
    for name in NAMES:
        window = open_popup(ask("s1", project=name))
        card = window._cards["s1"]
        assert all(approvals(card)), name
        assert not card._hint_label.isVisible(), name
        check_fits(window)
        assert name in card._project_label.toolTip()
        shut(window)


def check_several_cards():
    for count in (2, 5):
        window = open_popup(*[ask(f"s{i}", (SHORT, WIDE, LONG)[i % 3], NAMES[i % len(NAMES)]) for i in range(count)])
        check_fits(window)
        for card in window._cards.values():
            read(window, card)
            assert all(approvals(card)), (count, card.session.session_id)
            assert not card._hint_label.isVisible()
        shut(window)


def check_the_buttons_stay_beside_a_long_request():
    # On a low screen the text used to be taller than the list around it, and
    # its end took scrolling in two places.
    window = open_popup(ask("s1", LONG))
    card = window._cards["s1"]
    assert window._card_list.verticalScrollBar().maximum() == 0
    bar = card._text_view.verticalScrollBar()
    bar.setValue(bar.maximum())
    QTest.qWait(20)
    assert all(approvals(card))
    shut(window)


def check_a_long_request_still_waits():
    window = open_popup(ask("s1", LONG, "p" * 130))
    card = window._cards["s1"]
    assert not any(approvals(card)) and card._btn_deny.isEnabled()
    assert card._hint_label.isVisible() and "Scroll" in card._hint_label.text()
    read(window, card)
    assert all(approvals(card))
    shut(window)


def check_every_kind_of_card_fits():
    many = ["allow", "always", "deny", "never", "skip", "yes", "no", "block"]
    window = open_popup(
        ask("cut", alert_cut=True), ask("agy", tool="antigravity", alert_cut=True, alert_choices=["allow", "deny"]),
        ask("terminal", perm_request_id=""), ask("many", alert_choices=many), ask("tool", tool="t" * 200),
    )
    check_fits(window)
    window._cards["cut"]._on_delivered(popup.permission_delivery._result("ERROR", "word " * 60))
    QTest.qWait(40)
    check_fits(window)
    shut(window)


def check_the_hint_is_true_off_the_screen():
    window = open_popup(ask("s1"))
    card = window._cards["s1"]
    shut(window)
    popup._read_prompts.clear()
    window = popup.PermissionPopup(list(pending))
    window._refresh_timer.stop()
    screen = QApplication.primaryScreen().geometry()
    window.move(-window.width() + 60, screen.height() // 3)
    window.show()
    QTest.qWait(40)
    card = window._cards["s1"]
    assert not any(approvals(card))
    assert card._hint_label.isVisible() and "Scroll" not in card._hint_label.text()
    window.move(10, 10)
    window._auto_refresh()
    QTest.qWait(40)
    assert all(approvals(card)) and not card._hint_label.isVisible()
    shut(window)


def check_a_window_across_two_screens():
    screens = [s.geometry() for s in QApplication.screens()]
    if len(screens) < 2:
        return
    # What Qt calls one screen's right edge can be far left of the next one's
    # start, when they are scaled differently. The glass has no such gap.
    first, scale = screens[0], QApplication.screens()[0].devicePixelRatio()
    pending[:] = [ask("s1", WIDE)]
    popup._read_prompts.clear()
    window = popup.PermissionPopup(list(pending))
    window._refresh_timer.stop()
    window.move(first.right() - 150, 100)
    window.show()
    QTest.qWait(60)
    window._auto_refresh()
    QTest.qWait(40)
    card = window._cards["s1"]
    assert all(approvals(card)), (screens, scale, window.frameGeometry(), card._hint_label.text())
    shut(window)


def main():
    QApplication(sys.argv[:1])
    status_store.get_sessions = lambda: list(pending)
    popup.deliver_in_background = lambda *args: None
    failed = 0
    for name, check in list(globals().items()):
        if name.startswith("check_") and name != "check_fits":
            try:
                check()
                print("ok  ", name)
            except Exception:
                failed += 1
                print("FAIL", name)
                traceback.print_exc(file=sys.stdout)
    print([(s.geometry().getRect(), s.devicePixelRatio()) for s in QApplication.screens()])
    sys.stdout.flush()
    os._exit(1 if failed else 0)


if __name__ == "__main__":
    main()
