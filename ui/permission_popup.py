"""Rafiq permission popup — shows all pending permission sessions as stacked
cards so the user can respond to Claude Code / Antigravity permission prompts
directly from the desktop widget without switching to the terminal.

Each card displays:
  - Session header (project name, tool badge, status dot)
  - The whole request, line breaks kept, scrolling inside the card when long
  - One button per parsed choice token (Allow / Deny / Always / Skip / …)

Allow and Always stay off until the end of the request has been on screen, and
aren't there at all when part of the request is missing from the text. Deny
always works.

Clicking a button hands the raw choice token to permission_delivery (via
ui/permission_relay, off the GUI thread), which writes a nonce-bound response
file the session's waiting hook reads - for Claude Code and Antigravity
alike. If delivery fails (the hook stopped waiting, a write error), the card
says so and re-enables its buttons.

A Claude Code prompt with no request id (old hook install, widget not
running when it fired, or the hook's wait ran out) has no hook listening, so
its card shows "answer in the terminal" and a focus-only button instead: the
answer is never typed into a window on the user's behalf.

The popup auto-refreshes every second and removes resolved cards (sessions
that are no longer in 'permission' state). A card whose prompt changed under
it (e.g. remote buttons -> terminal only) is rebuilt. It closes
automatically when all sessions are resolved.
"""

import html
import math
import os
import re
import time
from pathlib import Path

from PySide6.QtCore import QPoint, QRect, QRectF, QSize, Qt, QTimer, Signal
from PySide6.QtGui import (
    QColor,
    QFont,
    QPainter,
    QRegion,
    QSyntaxHighlighter,
    QTextCharFormat,
    QTextCursor,
    QTextOption,
)
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QLayout,
    QProgressBar,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTextEdit,
    QVBoxLayout,
    QWidget,
)

import permission_delivery
import status_store
from ui.icons import make_icon
from ui.permission_relay import deliver_in_background

STYLE_PATH = Path(__file__).with_name("style.qss")

FAILURE_MESSAGES = {
    permission_delivery.STATUS_EXPIRED: "Request expired — respond in the terminal.",
    permission_delivery.STATUS_TERMINAL_ONLY: "This prompt requires response in the terminal.",
}
TERMINAL_ONLY_TEXT = "Respond in the terminal."
UNREAD_TEXT = "Scroll to the end to approve it."
OFF_SCREEN_TEXT = "Move this window fully onto the screen to approve it."

# Named one by one because Qt's own search leaves out fonts Windows does have,
# and then draws nothing at all where, say, an Ethiopic or Cherokee letter is.
REQUEST_FONTS = [
    "Consolas", "Segoe UI", "Segoe UI Symbol", "Segoe UI Historic", "Ebrima", "Gadugi", "Nirmala UI",
    "Leelawadee UI", "Myanmar Text", "Mongolian Baiti", "Javanese Text", "MV Boli", "Microsoft New Tai Lue",
    "Microsoft Tai Le", "Microsoft Yi Baiti", "Microsoft Himalaya", "Sylfaen",
]
POPUP_WIDTH = 500
REQUEST_TEXT_MIN_HEIGHT = 60
REQUEST_TEXT_MAX_HEIGHT = 260
SCREEN_MARGIN = 10
CARD_SIDE_MARGIN = 10
# What a card needs above and below its text.
CARD_FRAME_HEIGHT = 130
MAX_TOOL_CHARS = 20

# The prompts whose end has been on screen. Not kept on the card: closing the
# popup and opening it again builds new cards, and reading a long request twice
# would eat into the 20 seconds its hook waits.
_read_prompts = set()

# Friendly labels for well-known choice tokens
CHOICE_LABELS = {
    "y":     "Allow",
    "yes":   "Allow",
    "allow": "Allow",
    "n":     "Deny",
    "no":    "Deny",
    "deny":  "Deny",
    "block": "Deny",
    "always":  "Always",
    "never":   "Never",
    "skip":    "Skip",
}

# Token → CSS accent colour (malachite green and its spruce/mint tints)
CHOICE_COLORS = {
    "y": "#00a86b",   "yes": "#00a86b",   "allow": "#00a86b",
    "n": "#2c6b55",   "no":  "#2c6b55",   "deny":  "#2c6b55",  "block": "#2c6b55",
    "always": "#5eead4",
    "never":  "#2c6b55",
    "skip":   "#2c6b55",
}


def _choice_label(token):
    return CHOICE_LABELS.get(token.lower(), token)


def _choice_color(token):
    return CHOICE_COLORS.get(token.lower(), "#7fbaa1")


def _request_text(session):
    return str(session.alert_full or session.alert or "Approval required")


def _prompt_key(session):
    """What a card is about. The text is part of it: should it ever change
    under the same prompt, nobody has read the new one yet."""
    return (
        permission_delivery.prompt_fingerprint(session),
        _request_text(session),
        permission_delivery.is_request_text_cut(session),
    )


class ElidedLabel(QLabel):
    """One line that gives way instead of making everything around it wider.
    A long folder name used to push the end of the request, and the buttons,
    off the side of the popup."""

    def __init__(self, text, parent=None):
        super().__init__(text, parent)
        self.setTextFormat(Qt.PlainText)
        # A tooltip guesses at markup, and has no switch to turn that off.
        self.setToolTip(html.escape(text) if "<" in text else text)

    def minimumSizeHint(self):
        return QSize(0, super().minimumSizeHint().height())

    def paintEvent(self, event):
        painter = QPainter(self)
        painter.setPen(self.palette().color(self.foregroundRole()))
        shown = self.fontMetrics().elidedText(self.text(), Qt.ElideRight, self.width())
        painter.drawText(self.rect(), Qt.AlignLeft | Qt.AlignVCenter | Qt.TextSingleLine, shown)


class WrappingRow(QLayout):
    """A row that carries on below when it runs out of width, so no button
    ends up beyond the edge of a narrow popup."""

    def __init__(self, spacing):
        super().__init__()
        self._items = []
        self.setSpacing(spacing)
        self.setContentsMargins(0, 0, 0, 0)

    def addItem(self, item):
        self._items.append(item)

    def count(self):
        return len(self._items)

    def itemAt(self, index):
        return self._items[index] if 0 <= index < len(self._items) else None

    def takeAt(self, index):
        return self._items.pop(index) if 0 <= index < len(self._items) else None

    def expandingDirections(self):
        return Qt.Orientations()

    def hasHeightForWidth(self):
        return True

    def heightForWidth(self, width):
        return self._place(QRect(0, 0, width, 0), move=False)

    def minimumSize(self):
        height = max((item.sizeHint().height() for item in self._items), default=0)
        return QSize(0, height)

    def sizeHint(self):
        return self.minimumSize()

    def setGeometry(self, rect):
        super().setGeometry(rect)
        self._place(rect, move=True)

    def _place(self, rect, move):
        x, y, line_height = rect.x(), rect.y(), 0
        for item in self._items:
            size = item.sizeHint().boundedTo(QSize(rect.width(), item.sizeHint().height()))
            if x > rect.x() and x + size.width() > rect.x() + rect.width():
                x, y, line_height = rect.x(), y + line_height + self.spacing(), 0
            if move:
                item.setGeometry(QRect(QPoint(x, y), size))
            x += size.width() + self.spacing()
            line_height = max(line_height, size.height())
        return y + line_height - rect.y()


def _is_on_the_glass(rect, screen):
    """True if all of `rect` (global, seen from `screen`) is on some screen.

    Compared in real pixels: Qt shrinks each screen by its own scaling but
    leaves it where it was, so between two that are scaled differently it
    reports a gap that isn't there."""
    def real(area, of):
        origin, scale = of.geometry().topLeft(), of.devicePixelRatio()
        return QRectF(
            origin.x() + (area.x() - origin.x()) * scale, origin.y() + (area.y() - origin.y()) * scale,
            area.width() * scale, area.height() * scale,
        ).toAlignedRect()

    left = QRegion(real(rect, screen))
    for other in QApplication.screens():
        left = left.subtracted(QRegion(real(other.geometry(), other)))
    return left.isEmpty()


def _permission_wait_seconds():
    raw = os.environ.get("WIDGET_PERMISSION_WAIT_SECONDS", "20")
    try:
        return max(1, min(110, int(raw)))
    except ValueError:
        return 20


class RequestHighlighter(QSyntaxHighlighter):
    """Colours structured request labels and safety warnings without HTML."""

    _LABEL_RE = re.compile(r"【[^】\n]+】")

    def __init__(self, document):
        super().__init__(document)
        self._sandbox_fmt = QTextCharFormat()
        self._sandbox_fmt.setForeground(QColor("#fca5a5"))
        self._sandbox_fmt.setFontWeight(QFont.Bold)

        self._label_fmt = QTextCharFormat()
        self._label_fmt.setForeground(QColor("#5eead4"))
        self._label_fmt.setFontWeight(QFont.DemiBold)

        self._add_fmt = QTextCharFormat()
        self._add_fmt.setForeground(QColor("#6ee7b7"))

        self._del_fmt = QTextCharFormat()
        self._del_fmt.setForeground(QColor("#fda4af"))

    def highlightBlock(self, text):
        if "SANDBOX OFF" in text:
            self.setFormat(0, len(text), self._sandbox_fmt)
            return
        if text.startswith("│ +") or text.startswith("+ "):
            self.setFormat(0, len(text), self._add_fmt)
            return
        if text.startswith("│ -") or text.startswith("- "):
            self.setFormat(0, len(text), self._del_fmt)
            return
        for match in self._LABEL_RE.finditer(text):
            self.setFormat(match.start(), match.end() - match.start(), self._label_fmt)


class RequestText(QTextEdit):
    """The request, as tall as it needs to be up to a limit, then scrolling.

    Not a QLabel: that one never breaks a long word, so the end of a long
    argument was off the edge of the card, and it guesses at markup, so a
    command with tags in it could hide part of itself."""

    end_checked = Signal(str)  # what keeps the last line from being seen, or ""

    def __init__(self, text, parent=None):
        super().__init__(parent)
        self.setObjectName("permRequestText")
        # Painting is what starts a look, so there is none before the layout is
        # settled or while the card is hidden. The timer puts it after the
        # painting, where the answer may change other widgets.
        self._check_timer = QTimer(self)
        self._check_timer.setSingleShot(True)
        self._check_timer.timeout.connect(self._check_end)
        self.setReadOnly(True)
        self.setFrameShape(QFrame.NoFrame)
        font = QFont("Consolas", 9)
        font.setFamilies(REQUEST_FONTS)
        self.setFont(font)
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setPlainText(permission_delivery.force_left_to_right(text))
        self._highlighter = RequestHighlighter(self.document())
        self._max_height = REQUEST_TEXT_MAX_HEIGHT
        self.fit_height(POPUP_WIDTH)

    def set_max_height(self, height):
        self._max_height = max(REQUEST_TEXT_MIN_HEIGHT, min(height, REQUEST_TEXT_MAX_HEIGHT))

    def fit_height(self, width):
        # On a copy: the text on screen is wrapped to leave room for its
        # scrollbar, and wrapping it wider would hide the end of every line.
        copy = self.document().clone()
        copy.setTextWidth(width)
        needed = int(copy.size().height()) + 2
        self.setFixedHeight(min(needed, self._max_height))

    def paintEvent(self, event):
        super().paintEvent(event)
        self._check_timer.start(0)

    def _check_end(self):
        self.end_checked.emit(self.what_hides_the_end())

    def what_hides_the_end(self):
        """"" if all of the last line can be seen, else what to do about it.
        The scrollbar alone can't tell: the card may be below the fold of the
        list around it, or the window dragged partly off the screen."""
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.End)
        line = self.cursorRect(cursor)
        view = self.viewport()
        # As wide as the widest line: if any of them is cut off at the side,
        # this one stands in for it.
        width = min(math.ceil(self.document().idealWidth()), view.width())
        last_line = QRect(0, line.top(), width, line.height())
        if last_line.isEmpty() or not QRegion(last_line).subtracted(view.visibleRegion()).isEmpty():
            return UNREAD_TEXT
        on_glass = _is_on_the_glass(QRect(view.mapToGlobal(last_line.topLeft()), last_line.size()), self.screen())
        return "" if on_glass else OFF_SCREEN_TEXT

    def keyPressEvent(self, event):
        # Qt only scrolls a read-only text to its ends with Ctrl held.
        bar = self.verticalScrollBar()
        if event.key() == Qt.Key_End:
            bar.setValue(bar.maximum())
        elif event.key() == Qt.Key_Home:
            bar.setValue(bar.minimum())
        else:
            super().keyPressEvent(event)

    def sizeHint(self):
        return QSize(POPUP_WIDTH, self.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self.fit_height(self.viewport().width())


class PermissionCard(QFrame):
    """Single card representing one session that needs permission. Nothing in
    it may insist on a width: the popup decides that, by the screen."""

    height_changed = Signal()

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self.key = _prompt_key(session)
        self._is_cut = permission_delivery.is_request_text_cut(session)
        self._read = self.key in _read_prompts
        self._resolved = False
        self._choice_buttons = []  # (token, button)

        self.setObjectName("permCard")

        layout = QVBoxLayout(self)
        layout.setContentsMargins(CARD_SIDE_MARGIN, 8, CARD_SIDE_MARGIN, 10)
        layout.setSpacing(6)

        # --- Header row ---
        header = QHBoxLayout()
        header.setSpacing(6)

        alert_icon = QLabel()
        alert_icon.setPixmap(make_icon("warning", "#f59e0b", 14).pixmap(14, 14))
        alert_icon.setFixedSize(14, 14)
        header.addWidget(alert_icon)

        project = ElidedLabel(str(session.project))
        project.setObjectName("permProject")
        header.addWidget(project)
        self._project_label = project

        header.addStretch()

        self._countdown_label = QLabel("")
        self._countdown_label.setObjectName("permCountdownLabel")
        self._countdown_label.setVisible(False)
        header.addWidget(self._countdown_label)

        tool_badge = QLabel(f"[{str(session.tool)[:MAX_TOOL_CHARS]}]")
        tool_badge.setObjectName("permToolBadge")
        header.addWidget(tool_badge)

        layout.addLayout(header)

        # Countdown bar for remotely answerable prompts so users see time left
        # before Claude Code falls back to the terminal.
        self._wait_seconds = _permission_wait_seconds()
        self._countdown_bar = QProgressBar()
        self._countdown_bar.setObjectName("contextBar")
        self._countdown_bar.setTextVisible(False)
        self._countdown_bar.setRange(0, self._wait_seconds)
        self._countdown_bar.setValue(self._wait_seconds)
        self._countdown_bar.setVisible(permission_delivery.is_remotely_answerable(session))
        layout.addWidget(self._countdown_bar)
        self.update_countdown()

        # --- Message text ---
        self._text_view = RequestText(_request_text(session))
        self._text_view.end_checked.connect(self._on_end_checked)
        layout.addWidget(self._text_view)

        self._cut_label = QLabel(permission_delivery.cut_notice(session))
        self._cut_label.setObjectName("permWarnLabel")
        self._cut_label.setWordWrap(True)
        self._cut_label.setVisible(self._is_cut)
        layout.addWidget(self._cut_label)

        # --- Button row ---
        btn_row = WrappingRow(spacing=6)

        self._error_label = QLabel("")
        self._error_label.setObjectName("permWarnLabel")
        self._error_label.setWordWrap(True)
        self._error_label.hide()

        if permission_delivery.is_remotely_answerable(session):
            choices = session.alert_choices or ["y", "n"]
            if self._is_cut:
                choices = [t for t in choices if not permission_delivery.approves(session, t)]
            self._add_choice_buttons(btn_row, choices)
            if self._is_cut and permission_delivery.asks_in_terminal(session):
                self._add_focus_button(btn_row)
        else:
            notice = QLabel(TERMINAL_ONLY_TEXT)
            notice.setObjectName("permWarnLabel")
            btn_row.addWidget(notice)
            self._add_focus_button(btn_row)

        layout.addLayout(btn_row)
        self._buttons = self.findChildren(QPushButton)

        # Below the buttons, and with its room kept while it is hidden, so that
        # its coming and going never moves a button under the pointer - not on
        # this card, nor on the ones below it.
        hint_row = QWidget()
        hint_layout = QHBoxLayout(hint_row)
        hint_layout.setContentsMargins(0, 0, 0, 0)
        hint_layout.setSpacing(6)
        self._hint_label = QLabel(UNREAD_TEXT)
        self._hint_label.setObjectName("permWarnLabel")
        self._hint_label.setWordWrap(True)
        hint_layout.addWidget(self._hint_label, 1)

        self._jump_end_btn = QPushButton("End")
        self._jump_end_btn.setObjectName("permJumpEndBtn")
        self._jump_end_btn.setIcon(make_icon("arrow_down", "#fde047", 11))
        self._jump_end_btn.setIconSize(QSize(11, 11))
        self._jump_end_btn.setCursor(Qt.PointingHandCursor)
        self._jump_end_btn.setToolTip("Scroll to the end of this request")
        self._jump_end_btn.clicked.connect(self._jump_to_end)
        hint_layout.addWidget(self._jump_end_btn)

        self._hint_row = hint_row
        policy = hint_row.sizePolicy()
        policy.setRetainSizeWhenHidden(self._waits_for_reading())
        hint_row.setSizePolicy(policy)
        hint_row.hide()
        layout.addWidget(hint_row)
        layout.addWidget(self._error_label)
        self._update_buttons()

    def _is_held_back(self, token):
        return permission_delivery.approves(self.session, token) and (self._is_cut or not self._read)

    def _waits_for_reading(self):
        return not self._read and any(self._is_held_back(token) for token, _ in self._choice_buttons)

    def look_again(self):
        """For what happens without a repaint, such as dragging the window
        back onto the screen."""
        if self._waits_for_reading():
            self._text_view.viewport().update()

    def _update_buttons(self):
        for token, btn in self._choice_buttons:
            btn.setEnabled(not self._resolved and not self._is_held_back(token))

    def fit_into(self, width, max_height):
        # So that on a low screen the text and its buttons still fit together.
        self._text_view.set_max_height(max_height - CARD_FRAME_HEIGHT)
        # The height of the text depends on its width, and the popup needs that
        # before the layout gets around to telling the text.
        self._text_view.fit_height(width - 2 * CARD_SIDE_MARGIN)

    def update_countdown(self):
        if not permission_delivery.is_remotely_answerable(self.session):
            self._countdown_bar.setVisible(False)
            self._countdown_label.setVisible(False)
            return
        elapsed = max(0.0, time.time() - float(self.session.updated_at or time.time()))
        remaining = max(0, int(round(self._wait_seconds - elapsed)))
        self._countdown_bar.setValue(remaining)
        self._countdown_label.setText(f"{remaining}s")
        self._countdown_label.setVisible(True)
        tier = "critical" if remaining <= 5 else ("warn" if remaining <= 10 else "")
        if self._countdown_bar.property("tokenTier") != tier:
            self._countdown_bar.setProperty("tokenTier", tier)
            self._countdown_bar.style().unpolish(self._countdown_bar)
            self._countdown_bar.style().polish(self._countdown_bar)

    def _jump_to_end(self):
        bar = self._text_view.verticalScrollBar()
        bar.setValue(bar.maximum())

    def _on_end_checked(self, obstacle):
        if not self._waits_for_reading():
            return
        if not obstacle:
            self._read = True
            _read_prompts.add(self.key)
            self._update_buttons()
        else:
            self._hint_label.setText(obstacle)
            self._jump_end_btn.setVisible(obstacle == UNREAD_TEXT)
        self._hint_row.setVisible(bool(obstacle))

    def _add_focus_button(self, btn_row):
        focus_btn = QPushButton("Focus terminal")
        focus_btn.setObjectName("permNeutralBtn")
        focus_btn.setCursor(Qt.PointingHandCursor)
        focus_btn.clicked.connect(self._on_focus)
        btn_row.addWidget(focus_btn)
        self._focus_btn = focus_btn

    def _on_focus(self):
        # Focus only - starting PowerShell is non-blocking, so this is fine
        # on the GUI thread.
        if not permission_delivery.focus_terminal(self.session):
            self._error_label.setText("Couldn't find this session's terminal window.")
            self._error_label.show()
            self.height_changed.emit()

    def _add_choice_buttons(self, btn_row, choices):
        for token in choices:
            label = _choice_label(token)
            low = token.lower()
            is_allow = low in ("y", "yes", "allow", "always")
            is_deny = low in ("n", "no", "deny", "block", "never")
            btn = QPushButton(label)
            btn.setObjectName("permAllowBtn" if is_allow else ("permDenyBtn" if is_deny else "permNeutralBtn"))
            btn.setCursor(Qt.PointingHandCursor)
            btn.clicked.connect(lambda checked=False, t=token: self._on_choice(t))
            btn_row.addWidget(btn)
            self._choice_buttons.append((token, btn))
            setattr(self, f"_btn_{token}", btn)

    def _on_choice(self, token):
        # Checked again here: a button that is off is only how this looks.
        if self._resolved or self._is_held_back(token):
            return
        self._resolved = True
        self._error_label.hide()

        # Qt passes the focus of a button that is switched off to the next one
        # that works, where a second Space would answer another request.
        if any(btn.hasFocus() for _, btn in self._choice_buttons):
            self._text_view.setFocus()
        # Disable all buttons immediately: one click = one delivery attempt.
        self._update_buttons()

        deliver_in_background(self.session, token, self._on_delivered)

    def _on_delivered(self, result):
        if result.ok:
            return  # card is removed by the popup's refresh once resolved
        # Let the user retry (or go answer in the terminal) instead of leaving
        # a card that looks answered while the prompt is still waiting.
        self._resolved = False
        self._update_buttons()
        if result.status == permission_delivery.STATUS_TEXT_CUT:
            message = result.detail
        else:
            message = FAILURE_MESSAGES.get(result.status) or f"Delivery failed: {result.detail}"
        self._error_label.setText(message)
        self._error_label.show()
        self.height_changed.emit()


class CardList(QScrollArea):
    """As tall as its cards while they fit on the screen, then scrolling."""

    def __init__(self, content, parent=None):
        super().__init__(parent)
        self.setWidget(content)
        self.setWidgetResizable(True)
        self.setFrameShape(QFrame.NoFrame)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setStyleSheet("QScrollArea { background: transparent; border: none; }")
        self.setFixedHeight(0)  # until fit(); keeps minimumHeight() the real height

    def _height_at(self, width, max_height):
        layout = self.widget().layout()
        for i in range(layout.count()):
            layout.itemAt(i).widget().fit_into(width, max_height)
        layout.activate()
        return layout.totalHeightForWidth(width) if layout.hasHeightForWidth() else layout.totalSizeHint().height()

    def fit(self, width, max_height):
        needed = self._height_at(width, max_height)
        if needed > max_height:
            needed = self._height_at(width - self.verticalScrollBar().sizeHint().width(), max_height)
        self.setFixedHeight(min(needed, max_height))


class PermissionPopup(QWidget):
    """Frameless, translucent popup showing all pending permission sessions."""

    def __init__(self, sessions, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)

        self._root = QWidget(self)
        self._root.setObjectName("permRoot")
        if STYLE_PATH.exists():
            self.setStyleSheet(STYLE_PATH.read_text(encoding="utf-8"))

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._root)

        self._layout = QVBoxLayout(self._root)
        self._layout.setContentsMargins(10, 10, 10, 10)
        self._layout.setSpacing(4)

        # Title row
        title_row = QHBoxLayout()
        title = QLabel("Permission Request")
        title.setObjectName("permTitle")
        title_row.addWidget(title)
        title_row.addStretch()

        close_btn = QPushButton("")
        close_btn.setObjectName("permCloseBtn")
        close_btn.setIcon(make_icon("close", "#7fbaa1", 12))
        close_btn.setIconSize(QSize(12, 12))
        close_btn.setFixedSize(22, 22)
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.clicked.connect(self.close)
        title_row.addWidget(close_btn)
        self._layout.addLayout(title_row)

        # Divider
        div = QFrame()
        div.setObjectName("permDivider")
        div.setFrameShape(QFrame.HLine)
        self._layout.addWidget(div)

        # Cards container
        cards = QWidget()
        cards.setObjectName("permCards")
        self._cards_layout = QVBoxLayout(cards)
        self._cards_layout.setContentsMargins(0, 0, 0, 0)
        self._cards_layout.setSpacing(6)
        self._card_list = CardList(cards)
        self._layout.addWidget(self._card_list)

        # Session id → PermissionCard
        self._cards: dict[str, PermissionCard] = {}
        self._build_cards(sessions)

        # Auto-refresh timer: remove resolved cards, close popup when empty
        self._refresh_timer = QTimer(self)
        self._refresh_timer.timeout.connect(self._auto_refresh)
        self._refresh_timer.start(1000)

    def _build_cards(self, sessions):
        for s in sessions:
            if s.display_status == "permission" and s.session_id not in self._cards:
                card = PermissionCard(s)
                card.height_changed.connect(self._fit_to_screen)
                self._cards[s.session_id] = card
                self._cards_layout.addWidget(card)
        self._fit_to_screen()

    def _fit_to_screen(self, screen=None):
        """Sizes the window to its cards, but never past the screen: buttons
        beyond the edge could not be reached at all."""
        screen = screen or self.screen() or QApplication.primaryScreen()
        if screen is None:
            self.adjustSize()
            return
        avail = screen.availableGeometry()
        before = self.size()
        # Fixed, because Qt otherwise caps a window at two thirds of its screen
        # and lets what is inside stick out at the side.
        width = min(POPUP_WIDTH, avail.width() - 2 * SCREEN_MARGIN)
        self.setFixedWidth(width)
        self._layout.activate()
        title_height = self._layout.totalSizeHint().height() - self._card_list.minimumHeight()
        margins = self._layout.contentsMargins()
        self._card_list.fit(
            width - margins.left() - margins.right(), max(120, avail.height() - 2 * SCREEN_MARGIN - title_height)
        )
        self.adjustSize()
        # Only after it grew: this runs every second, and must not pull back a
        # window the user has dragged partly off the screen.
        if self.isVisible() and self.size() != before:
            bottom = avail.y() + avail.height() - self.height() - SCREEN_MARGIN
            self.move(self.x(), max(avail.y() + SCREEN_MARGIN, min(self.y(), bottom)))

    def update_sessions(self, sessions):
        """Called when the user clicks Rafiq again while popup is open — add
        any new permission sessions as new cards."""
        self._build_cards(sessions)

    def _auto_refresh(self):
        """Remove cards for sessions that are no longer in permission state,
        and rebuild cards whose prompt changed under them."""
        current = status_store.get_sessions()
        pending = {s.session_id: s for s in current if s.display_status == "permission"}

        # A card is stale when its session resolved OR its prompt changed -
        # typically the Claude Code hook's wait ran out, so the remote buttons
        # on the card can no longer work and it must turn terminal-only.
        changed = [
            sid for sid, card in self._cards.items()
            if sid in pending and _prompt_key(pending[sid]) != card.key
        ]
        _read_prompts.intersection_update({_prompt_key(s) for s in pending.values()})
        to_remove = [sid for sid in list(self._cards) if sid not in pending] + changed
        for sid in to_remove:
            card = self._cards.pop(sid)
            self._cards_layout.removeWidget(card)
            card.deleteLater()
        if changed:
            self._build_cards([pending[sid] for sid in changed])

        if not self._cards:
            self.close()
            return

        self._fit_to_screen()
        for card in self._cards.values():
            card.look_again()
            card.update_countdown()

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape:
            self.close()
            return
        super().keyPressEvent(event)

    def position_above(self, x, y, width=190):
        """Position the popup above the Rafiq avatar."""
        center_x = x + (width // 2)
        screen = (
            QApplication.screenAt(QPoint(int(center_x), int(y)))
            or QApplication.primaryScreen()
        )
        avail = screen.availableGeometry() if screen else None
        self._fit_to_screen(screen)

        w = self.width()
        h = self.height()

        target_x = center_x - (w // 2)
        target_y = y - h - 8

        if avail is not None:
            target_x = max(avail.x() + 10, min(target_x, avail.x() + avail.width() - w - 10))
            target_y = max(avail.y() + 10, target_y)

        self.move(int(target_x), int(target_y))

    # Allow dragging the popup
    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if event.buttons() & Qt.LeftButton and hasattr(self, "_drag_offset"):
            self.move(event.globalPosition().toPoint() - self._drag_offset)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)
