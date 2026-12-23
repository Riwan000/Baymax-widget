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

from PySide6.QtCore import QPoint, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QColor, QFont, QRegion, QTextCursor, QTextOption
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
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

FAILURE_MESSAGES = {
    permission_delivery.STATUS_EXPIRED: "Request expired — respond in the terminal.",
    permission_delivery.STATUS_TERMINAL_ONLY: "This prompt requires response in the terminal.",
}
TERMINAL_ONLY_TEXT = "Respond in the terminal."
UNREAD_TEXT = "Scroll to the end to approve it."

# Named one by one because Qt's own search leaves out fonts Windows does have,
# and then draws nothing at all where, say, an Ethiopic or Cherokee letter is.
REQUEST_FONTS = [
    "Consolas", "Segoe UI", "Segoe UI Symbol", "Segoe UI Historic", "Ebrima", "Gadugi", "Nirmala UI",
    "Leelawadee UI", "Myanmar Text", "Mongolian Baiti", "Javanese Text", "MV Boli", "Microsoft New Tai Lue",
    "Microsoft Tai Le", "Microsoft Yi Baiti", "Microsoft Himalaya", "Sylfaen",
]
REQUEST_TEXT_WIDTH = 440
REQUEST_TEXT_MAX_HEIGHT = 260
SCREEN_MARGIN = 10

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


class RequestText(QTextEdit):
    """The request, as tall as it needs to be up to a limit, then scrolling.

    Not a QLabel: that one never breaks a long word, so the end of a long
    argument was off the edge of the card, and it guesses at markup, so a
    command with tags in it could hide part of itself."""

    end_checked = Signal(bool)  # whether the last line is on screen right now

    def __init__(self, text, parent=None):
        super().__init__(parent)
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
        self.setStyleSheet("QTextEdit { background: transparent; color: #a7f3d0; border: none; }")
        self.setWordWrapMode(QTextOption.WrapAtWordBoundaryOrAnywhere)
        self.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.setSizePolicy(QSizePolicy.Expanding, QSizePolicy.Fixed)
        self.setPlainText(permission_delivery.force_left_to_right(text))
        self._fit_height(REQUEST_TEXT_WIDTH)

    def _fit_height(self, width):
        self.document().setTextWidth(width)
        needed = int(self.document().size().height()) + 2
        self.setFixedHeight(min(needed, REQUEST_TEXT_MAX_HEIGHT))

    def paintEvent(self, event):
        super().paintEvent(event)
        self._check_timer.start(0)

    def _check_end(self):
        self.end_checked.emit(self.is_end_on_screen())

    def is_end_on_screen(self):
        """True if all of the last line can be seen. The scrollbar alone can't
        tell: the card may be below the fold of the list around it, or the
        window dragged partly off the screen."""
        cursor = QTextCursor(self.document())
        cursor.movePosition(QTextCursor.End)
        line = self.cursorRect(cursor)
        view = self.viewport()
        last_line = QRect(0, line.top(), view.width(), line.height())
        if last_line.isEmpty() or not QRegion(last_line).subtracted(view.visibleRegion()).isEmpty():
            return False
        beyond_screens = QRegion(QRect(view.mapToGlobal(last_line.topLeft()), last_line.size()))
        for screen in QApplication.screens():
            beyond_screens = beyond_screens.subtracted(QRegion(screen.geometry()))
        return beyond_screens.isEmpty()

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
        return QSize(REQUEST_TEXT_WIDTH, self.height())

    def resizeEvent(self, event):
        super().resizeEvent(event)
        if event.size().width() != event.oldSize().width():
            self._fit_height(self.viewport().width())


class PermissionCard(QFrame):
    """Single card representing one session that needs permission."""

    def __init__(self, session, parent=None):
        super().__init__(parent)
        self.session = session
        self.key = _prompt_key(session)
        self._is_cut = permission_delivery.is_request_text_cut(session)
        self._read = self.key in _read_prompts
        self._resolved = False
        self._choice_buttons = []  # (token, button)

        self.setObjectName("permCard")
        self.setStyleSheet("""
            QFrame#permCard {
                background-color: rgba(8, 51, 41, 200);
                border: 1px solid rgba(255, 255, 255, 24);
                border-radius: 6px;
                margin: 2px 0px;
            }
        """)

        layout = QVBoxLayout(self)
        layout.setContentsMargins(10, 8, 10, 10)
        layout.setSpacing(6)

        # --- Header row ---
        header = QHBoxLayout()
        header.setSpacing(6)

        alert_icon = QLabel()
        alert_icon.setPixmap(make_icon("warning", "#f59e0b", 14).pixmap(14, 14))
        alert_icon.setFixedSize(14, 14)
        header.addWidget(alert_icon)

        project = QLabel(session.project)
        project.setFont(QFont("Segoe UI", 10, QFont.DemiBold))
        project.setStyleSheet("color: #f0fdf4;")
        header.addWidget(project)

        header.addStretch()

        tool_badge = QLabel(f"[{session.tool}]")
        tool_badge.setFont(QFont("Segoe UI", 9))
        tool_badge.setStyleSheet(
            "color: #a7f3d0; background: rgba(0, 168, 107, 24);"
            " border: 1px solid rgba(0, 168, 107, 60); border-radius: 4px; padding: 1px 5px;"
        )
        header.addWidget(tool_badge)

        layout.addLayout(header)

        # --- Message text ---
        self._text_view = RequestText(_request_text(session))
        self._text_view.end_checked.connect(self._on_end_checked)
        layout.addWidget(self._text_view)

        self._cut_label = QLabel(permission_delivery.cut_notice(session))
        self._cut_label.setWordWrap(True)
        self._cut_label.setFont(QFont("Segoe UI", 9, QFont.DemiBold))
        self._cut_label.setStyleSheet("color: #fbbf24;")
        self._cut_label.setVisible(self._is_cut)
        layout.addWidget(self._cut_label)

        # --- Button row ---
        btn_row = QHBoxLayout()
        btn_row.setSpacing(6)
        btn_row.setAlignment(Qt.AlignLeft)

        self._error_label = QLabel("")
        self._error_label.setWordWrap(True)
        self._error_label.setFont(QFont("Segoe UI", 8))
        self._error_label.setStyleSheet("color: #fbbf24;")
        self._error_label.hide()

        if permission_delivery.is_remotely_answerable(session):
            choices = session.alert_choices or ["y", "n"]
            if self._is_cut:
                choices = [t for t in choices if not permission_delivery.approves(session, t)]
            self._add_choice_buttons(btn_row, choices)
            if self._is_cut and permission_delivery.asks_in_terminal(session):
                btn_row.addStretch()
                self._add_focus_button(btn_row)
        else:
            notice = QLabel(TERMINAL_ONLY_TEXT)
            notice.setFont(QFont("Segoe UI", 9))
            notice.setStyleSheet("color: #fbbf24;")
            btn_row.addWidget(notice)
            btn_row.addStretch()
            self._add_focus_button(btn_row)

        layout.addLayout(btn_row)
        self._buttons = self.findChildren(QPushButton)

        # Below the buttons, and with its room kept while it is hidden, so that
        # its coming and going never moves a button under the pointer - not on
        # this card, nor on the ones below it.
        self._hint_label = QLabel(UNREAD_TEXT)
        self._hint_label.setFont(QFont("Segoe UI", 8))
        self._hint_label.setStyleSheet("color: #fbbf24;")
        policy = self._hint_label.sizePolicy()
        policy.setRetainSizeWhenHidden(self._waits_for_reading())
        self._hint_label.setSizePolicy(policy)
        self._hint_label.hide()
        layout.addWidget(self._hint_label)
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

    def _on_end_checked(self, on_screen):
        if not self._waits_for_reading():
            return
        if on_screen:
            self._read = True
            _read_prompts.add(self.key)
            self._update_buttons()
        self._hint_label.setVisible(not on_screen)

    def _add_focus_button(self, btn_row):
        focus_btn = QPushButton("Focus terminal")
        focus_btn.setFont(QFont("Segoe UI", 9, QFont.Bold))
        focus_btn.setCursor(Qt.PointingHandCursor)
        focus_btn.setStyleSheet("""
            QPushButton {
                background: rgba(0, 168, 107, 15);
                color: #a7f3d0;
                border: 1px solid #2c6b55;
                border-radius: 6px;
                padding: 4px 14px;
            }
            QPushButton:hover { background: rgba(0, 168, 107, 40); color: #ffffff; }
        """)
        focus_btn.clicked.connect(self._on_focus)
        btn_row.addWidget(focus_btn)
        self._focus_btn = focus_btn

    def _on_focus(self):
        # Focus only - starting PowerShell is non-blocking, so this is fine
        # on the GUI thread.
        if not permission_delivery.focus_terminal(self.session):
            self._error_label.setText("Couldn't find this session's terminal window.")
            self._error_label.show()
            self.adjustSize()

    def _add_choice_buttons(self, btn_row, choices):
        for token in choices:
            label = _choice_label(token)
            color = _choice_color(token)
            is_allow = token.lower() in ("y", "yes", "allow", "always")
            btn = QPushButton(label)
            btn.setFont(QFont("Segoe UI", 9, QFont.Bold))
            btn.setCursor(Qt.PointingHandCursor)
            if is_allow:
                btn.setStyleSheet(f"""
                    QPushButton {{
                        background: rgba(0, 168, 107, 36);
                        color: #f0fdf4;
                        border: 1px solid {color};
                        border-radius: 5px;
                        padding: 4px 14px;
                    }}
                    QPushButton:hover {{
                        background: {color};
                        color: #ffffff;
                    }}
                    QPushButton:disabled {{
                        background: rgba(6, 26, 20, 120);
                        color: #144636;
                        border-color: #0d4234;
                    }}
                """)
            else:
                btn.setStyleSheet(f"""
                    QPushButton {{
                        background: rgba(0, 168, 107, 18);
                        color: #a7f3d0;
                        border: 1px solid {color};
                        border-radius: 5px;
                        padding: 4px 14px;
                    }}
                    QPushButton:hover {{
                        background: rgba(0, 168, 107, 42);
                        color: #ffffff;
                    }}
                    QPushButton:disabled {{
                        background: rgba(6, 26, 20, 120);
                        color: #144636;
                        border-color: #0d4234;
                    }}
                """)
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
        self.adjustSize()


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

    def fit(self, max_height):
        content = self.widget()
        content.layout().activate()
        needed = content.sizeHint()
        overflow = needed.height() > max_height
        bar = self.verticalScrollBar().sizeHint().width() if overflow else 0
        self.setFixedHeight(min(needed.height(), max_height))
        self.setMinimumWidth(needed.width() + bar)


class PermissionPopup(QWidget):
    """Frameless, translucent popup showing all pending permission sessions."""

    def __init__(self, sessions, parent=None):
        super().__init__(parent)
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setMinimumWidth(320)
        self.setMaximumWidth(540)

        self._root = QWidget(self)
        self._root.setObjectName("permRoot")
        self._root.setStyleSheet("""
            QWidget#permRoot {
                background-color: rgba(6, 26, 20, 248);
                border: 1px solid rgba(0, 168, 107, 65);
                border-radius: 8px;
            }
        """)

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(self._root)

        self._layout = QVBoxLayout(self._root)
        self._layout.setContentsMargins(10, 10, 10, 10)
        self._layout.setSpacing(4)

        # Title row
        title_row = QHBoxLayout()
        title = QLabel("Permission Request")
        title.setFont(QFont("Segoe UI", 10, QFont.DemiBold))
        title.setStyleSheet("color: #f0fdf4;")
        title_row.addWidget(title)
        title_row.addStretch()

        close_btn = QPushButton("✕")
        close_btn.setFont(QFont("Segoe UI", 10))
        close_btn.setCursor(Qt.PointingHandCursor)
        close_btn.setStyleSheet("""
            QPushButton {
                background: transparent;
                color: #7fbaa1;
                border: none;
                padding: 2px 6px;
                border-radius: 5px;
            }
            QPushButton:hover { background: rgba(0, 168, 107, 36); color: #f0fdf4; }
        """)
        close_btn.clicked.connect(self.close)
        title_row.addWidget(close_btn)
        self._layout.addLayout(title_row)

        # Divider
        div = QFrame()
        div.setFrameShape(QFrame.HLine)
        div.setStyleSheet("background-color: rgba(0, 168, 107, 45); min-height: 1px; max-height: 1px; border: none;")
        self._layout.addWidget(div)

        # Cards container
        cards = QWidget()
        cards.setObjectName("permCards")
        cards.setStyleSheet("QWidget#permCards { background: transparent; }")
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
                self._cards[s.session_id] = card
                self._cards_layout.addWidget(card)
        self._fit_to_screen()

    def _fit_to_screen(self):
        """Sizes the window to its cards, but never past the screen: buttons
        below the edge could not be reached at all."""
        screen = self.screen() or QApplication.primaryScreen()
        if screen is None:
            self.adjustSize()
            return
        avail = screen.availableGeometry()
        before = self.size()
        self._layout.activate()
        title_height = self._layout.totalSizeHint().height() - self._card_list.minimumHeight()
        self._card_list.fit(max(120, avail.height() - 2 * SCREEN_MARGIN - title_height))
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

    def position_above(self, x, y, width=190):
        """Position the popup above the Rafiq avatar."""
        self._fit_to_screen()
        center_x = x + (width // 2)
        screen = (
            QApplication.screenAt(QPoint(int(center_x), int(y)))
            or QApplication.primaryScreen()
        )
        avail = screen.availableGeometry() if screen else None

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
