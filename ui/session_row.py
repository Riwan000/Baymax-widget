"""A single session row: accent bar, project name, task, metrics, and hover actions."""

from pathlib import Path

from PySide6.QtCore import QSize, Qt, Signal
from PySide6.QtGui import QFontMetrics, QIcon, QPixmap
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QLabel,
    QProgressBar,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

import status_store
from ui.icons import make_icon, make_tool_monogram_pixmap

ASSETS_DIR = Path(__file__).resolve().parent / "assets"

TOOL_ICONS = {
    "claude": ASSETS_DIR / "claude.png",
    "antigravity": ASSETS_DIR / "antigravity.png",
    "cursor": ASSETS_DIR / "cursor.png",
    "opencode": ASSETS_DIR / "opencode.png",
}

_TOOL_PIXMAP_CACHE = {}


def get_tool_pixmap(tool_name: str, size: int = 16) -> QPixmap:
    cache_key = (tool_name, size)
    if cache_key in _TOOL_PIXMAP_CACHE:
        return _TOOL_PIXMAP_CACHE[cache_key]

    path = TOOL_ICONS.get(tool_name)
    if path and path.exists():
        icon = QIcon(str(path))
        pixmap = icon.pixmap(size, size)
        if not pixmap.isNull():
            _TOOL_PIXMAP_CACHE[cache_key] = pixmap
            return pixmap
    fallback = make_tool_monogram_pixmap(tool_name, size=size)
    _TOOL_PIXMAP_CACHE[cache_key] = fallback
    return fallback

STATUS_LABELS = {
    "idle": "waiting",
    "running": "running",
    "finished": "finished",
    "stale": "possibly closed",
    "permission": "needs permission",
}

# Verb shown next to the project name while a tool is active, inferred from the
# last PreToolUse call. Unrecognized tools (custom/MCP) fall back to "Working".
TOOL_PERSONALITY = {
    # Claude Code tools
    "Read": "Reading",
    "NotebookEdit": "Reading",
    "Edit": "Editing",
    "Write": "Editing",
    "Bash": "Running",
    "Grep": "Searching",
    "Glob": "Searching",
    "WebFetch": "Searching",
    "WebSearch": "Searching",
    "TodoWrite": "Planning",
    "Task": "Delegating",
    # Antigravity tools
    "view_file": "Reading",
    "replace_file_content": "Editing",
    "write_to_file": "Writing",
    "run_command": "Running",
    "grep_search": "Searching",
    "find_by_name": "Finding",
    "read_url_content": "Fetching",
    "search_web": "Searching",
    "invoke_subagent": "Delegating",
    "define_subagent": "Defining",
    "manage_subagents": "Managing",
    "manage_task": "Managing",
    "schedule": "Scheduling",
    "ask_question": "Asking",
    "generate_image": "Generating",
    # OpenCode tool names (lowercase ids from its own tool registry)
    "read": "Reading",
    "write": "Writing",
    "edit": "Editing",
    "patch": "Editing",
    "bash": "Running",
    "grep": "Searching",
    "glob": "Searching",
    "list": "Listing",
    "webfetch": "Fetching",
    "websearch": "Searching",
    "task": "Delegating",
    "todowrite": "Planning",
    "question": "Asking",
    "execute": "Running",
    "search": "Searching",
}
TOOL_PERSONALITY_FALLBACK = "Working"

# Shown when a session has no active tool call. permission/stale are
# deliberately absent here - they already have their own dedicated visual
# treatment (blinking alert / "possibly closed" status word) and a
# status tag would just be redundant noise on top of that.
STATUS_PERSONALITY = {
    "idle": "Idle",
    "running": "Processing",
    "finished": "Completed",
}

TASK_ELIDE_MIN_WIDTH = 80
TASK_ELIDE_PADDING = 4
# OpenCode/OpenRouter model ids ("deepseek-v4.1-flash-1017") are much longer
# than Claude's; without a cap the pill's minimum size shoves the row wider
# than the window and its right edge is clipped instead of elided.
MODEL_LABEL_MAX_WIDTH = 150
CONTEXT_BAR_MAX = 200_000


def _personality_text(session):
    if session.display_status == "running" and session.current_tool:
        return TOOL_PERSONALITY.get(session.current_tool, TOOL_PERSONALITY_FALLBACK)
    return STATUS_PERSONALITY.get(session.display_status, "")


def _apply_property(widget, name, value):
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class SessionRow(QFrame):
    clicked = Signal(object)

    def __init__(self, session, compact=False, parent=None):
        super().__init__(parent)
        self.setObjectName("sessionRow")
        self.session_id = session.session_id
        self._task_text = ""
        self._last_render_sig = None
        self._compact = bool(compact)
        self._hovered = False
        self.setCursor(Qt.PointingHandCursor)

        outer = QHBoxLayout(self)
        outer.setContentsMargins(0, 0, 10, 0)
        outer.setSpacing(10)

        self.accent_bar = QFrame()
        self.accent_bar.setObjectName("accentBar")
        self.accent_bar.setFixedWidth(4)
        outer.addWidget(self.accent_bar)

        self._body = QVBoxLayout()
        self._body.setContentsMargins(0, 6 if self._compact else 8, 0, 5 if self._compact else 6)
        self._body.setSpacing(3)

        header = QHBoxLayout()
        header.setSpacing(6)

        self.tool_badge_label = QLabel()
        self.tool_badge_label.setObjectName("toolBadgeLabel")
        self.tool_badge_label.setAlignment(Qt.AlignCenter)
        header.addWidget(self.tool_badge_label, alignment=Qt.AlignVCenter)

        self.project_label = QLabel()
        self.project_label.setObjectName("projectLabel")
        header.addWidget(self.project_label)

        self.personality_label = QLabel()
        self.personality_label.setObjectName("personalityLabel")
        header.addWidget(self.personality_label)

        header.addStretch(1)

        self.token_label = QLabel()
        self.token_label.setObjectName("tokenLabel")
        header.addWidget(self.token_label, alignment=Qt.AlignVCenter)

        self.time_label = QLabel()
        self.time_label.setObjectName("timeLabel")
        header.addWidget(self.time_label, alignment=Qt.AlignVCenter)

        # Quick-action buttons shown on hover in place of the relative time.
        self.focus_btn = self._make_action_button("focus", "Focus terminal window")
        self.focus_btn.clicked.connect(self._on_focus_clicked)
        header.addWidget(self.focus_btn, alignment=Qt.AlignVCenter)

        self.copy_cwd_btn = self._make_action_button("copy", "Copy project path")
        self.copy_cwd_btn.clicked.connect(self._copy_cwd)
        header.addWidget(self.copy_cwd_btn, alignment=Qt.AlignVCenter)

        self._body.addLayout(header)

        self._task_container = QWidget()
        self._task_container.setAttribute(Qt.WA_TranslucentBackground)
        task_row = QHBoxLayout(self._task_container)
        task_row.setContentsMargins(0, 0, 0, 0)
        task_row.setSpacing(6)

        self.task_label = QLabel()
        # The default guesses, and would draw a command with tags in it as markup.
        self.task_label.setTextFormat(Qt.PlainText)
        self.task_label.setObjectName("taskLabel")
        # Without this, Qt's layout treats the label's full (un-elided) text
        # width as its minimum size, so adding a third pill (model, alongside
        # token/context) could make the row wider than the window itself and
        # silently clip the rightmost pill instead of shrinking this label -
        # _apply_task_elide() already re-truncates the text to whatever width
        # it's actually given, so it's safe to let layout shrink it to 0.
        self.task_label.setMinimumWidth(0)
        task_row.addWidget(self.task_label, 1)

        self.linked_todo_label = QLabel()
        self.linked_todo_label.setObjectName("linkedTodoBadge")
        self.linked_todo_label.setVisible(False)
        task_row.addWidget(self.linked_todo_label, alignment=Qt.AlignVCenter)

        # Model and context pills share the task/prompt line rather than the
        # header, since they're per-turn details like the task text next to
        # them - not identity info like the project name and per-turn token
        # pill above.
        self.model_label = QLabel()
        self.model_label.setObjectName("modelLabel")
        task_row.addWidget(self.model_label, alignment=Qt.AlignVCenter)

        self.context_label = QLabel()
        self.context_label.setObjectName("contextLabel")
        task_row.addWidget(self.context_label, alignment=Qt.AlignVCenter)

        # Cumulative lifetime prompt size, distinct from the current-window
        # pill to its left. Only shown when it actually differs (OpenCode
        # rows, where session_v2 exposes running totals only) - for Claude and
        # Antigravity the two numbers are identical, so a second pill would
        # just restate the first.
        self.session_total_label = QLabel()
        self.session_total_label.setObjectName("sessionTotalLabel")
        task_row.addWidget(self.session_total_label, alignment=Qt.AlignVCenter)

        self._body.addWidget(self._task_container)

        # Hairline context pressure bar along the bottom edge of the row.
        self.context_bar = QProgressBar()
        self.context_bar.setObjectName("contextBar")
        self.context_bar.setTextVisible(False)
        self.context_bar.setRange(0, CONTEXT_BAR_MAX)
        self.context_bar.setValue(0)
        self.context_bar.setVisible(False)
        self._body.addWidget(self.context_bar)

        outer.addLayout(self._body)

        self._sync_hover_actions()
        self._task_container.setVisible(not self._compact)
        self.update_session(session)

    def _make_action_button(self, icon_name, tooltip):
        btn = QPushButton()
        btn.setObjectName("rowActionBtn")
        btn.setIcon(make_icon(icon_name, "#a7f3d0", 12))
        btn.setIconSize(QSize(12, 12))
        btn.setFixedSize(18, 18)
        btn.setCursor(Qt.PointingHandCursor)
        btn.setToolTip(tooltip)
        btn.setVisible(False)
        return btn

    def _on_focus_clicked(self):
        # A method, not a lambda: one holding self kept removed rows alive until
        # Python's collector ran, which can be on a thread Qt must not be freed on.
        self.clicked.emit(self.session)

    def _copy_cwd(self):
        if not self.session.cwd:
            return
        clipboard = QApplication.clipboard()
        if clipboard is not None:
            clipboard.setText(self.session.cwd)

    def _sync_hover_actions(self):
        show_actions = self._hovered
        self.focus_btn.setVisible(show_actions)
        self.copy_cwd_btn.setVisible(show_actions and bool(getattr(self, "session", None) and self.session.cwd))
        self.time_label.setVisible(not show_actions)

    def set_compact(self, compact):
        compact = bool(compact)
        if compact == self._compact:
            return
        self._compact = compact
        self._task_container.setVisible(not self._compact)
        self._body.setContentsMargins(0, 5 if self._compact else 8, 0, 5 if self._compact else 6)

    def update_session(self, session):
        self.session = session
        linked = getattr(session, "linked_todo", None)
        time_text = status_store.format_relative(session.age_seconds)
        render_sig = (
            session.display_status,
            session.tool,
            session.project,
            session.current_tool,
            session.current_tool_detail,
            session.alert,
            session.task,
            session.prompt,
            session.tokens_in,
            session.tokens_out,
            session.context_tokens,
            session.context_window,
            session.model,
            session.cwd,
            linked,
            time_text,
        )
        if render_sig == self._last_render_sig:
            return
        self._last_render_sig = render_sig

        _apply_property(self, "status", session.display_status)
        _apply_property(self.accent_bar, "status", session.display_status)
        _apply_property(self.accent_bar, "blink", "off")

        tool_name = session.tool.lower() if hasattr(session, "tool") and session.tool else "claude"
        pixmap = get_tool_pixmap(tool_name, size=16)
        self.tool_badge_label.setText("")
        self.tool_badge_label.setPixmap(pixmap)
        self.tool_badge_label.setFixedSize(16, 16)
        self.tool_badge_label.setToolTip(f"{tool_name.capitalize()} session")

        self.project_label.setText(session.project)
        self.personality_label.setText(_personality_text(session))

        if session.display_status == "permission" and session.alert:
            self._task_text = session.alert
        elif session.current_tool_detail:
            self._task_text = session.current_tool_detail
        else:
            self._task_text = session.task or STATUS_LABELS.get(session.display_status, "")
        self._apply_task_elide()

        if linked:
            fm = QFontMetrics(self.linked_todo_label.font())
            self.linked_todo_label.setText(fm.elidedText(str(linked), Qt.ElideRight, 96))
            self.linked_todo_label.setToolTip(f"Linked task: {linked}")
        self.linked_todo_label.setVisible(bool(linked))

        tool_display = tool_name.capitalize()
        status_word = STATUS_LABELS.get(session.display_status, session.display_status)
        window_value = session.context_window or session.context_tokens
        tooltip_lines = [f"[{tool_display}] {session.project} — {status_word}", session.task or "(no task yet)"]
        if session.has_tokens:
            total = session.tokens_in + session.tokens_out
            tooltip_lines.append(
                f"Last turn: {total:,} tokens (in: {session.tokens_in:,}, out: {session.tokens_out:,})"
            )
        if window_value:
            tooltip_lines.append(f"Context window (latest turn): {window_value:,} tokens")
            if session.context_tokens and session.context_tokens != window_value:
                tooltip_lines.append(
                    f"Context so far (all turns): {session.context_tokens:,} tokens"
                )
        if session.has_model:
            tooltip_lines.append(f"Model: {session.model}")
        if linked:
            tooltip_lines.append(f"Task: {linked}")
        tooltip_lines.append(session.cwd)
        self.setToolTip("\n".join(tooltip_lines))

        if session.has_tokens:
            total = session.tokens_in + session.tokens_out
            self.token_label.setText(f"{status_store.format_tokens(total)} tok")
            _apply_property(self.token_label, "tokenTier", status_store.token_tier(total))
        else:
            self.token_label.setText("")
        self.token_label.setVisible(session.has_tokens)

        if window_value:
            tier = status_store.token_tier(window_value)
            self.context_label.setText(f"{status_store.format_tokens(window_value)} ctx")
            _apply_property(self.context_label, "tokenTier", tier)
            self.context_bar.setValue(min(CONTEXT_BAR_MAX, int(window_value)))
            _apply_property(self.context_bar, "tokenTier", tier)
        else:
            self.context_label.setText("")
            self.context_bar.setValue(0)
        self.context_label.setVisible(bool(window_value))
        self.context_bar.setVisible(bool(window_value))

        show_total = session.context_tokens > 0 and session.context_tokens != window_value
        if show_total:
            self.session_total_label.setText(f"Σ {status_store.format_tokens(session.context_tokens)}")
            _apply_property(
                self.session_total_label, "tokenTier", status_store.token_tier(session.context_tokens)
            )
        else:
            self.session_total_label.setText("")
        self.session_total_label.setVisible(show_total)

        if session.has_model:
            text = status_store.short_model_label(session.model)
            fm = QFontMetrics(self.model_label.font())
            self.model_label.setText(fm.elidedText(text, Qt.ElideRight, MODEL_LABEL_MAX_WIDTH - 12))
        else:
            self.model_label.setText("")
        self.model_label.setVisible(session.has_model)

        self.time_label.setText(time_text)
        self._sync_hover_actions()

    def set_blink(self, on):
        if self.session.display_status != "permission":
            return
        state = "on" if on else "off"
        _apply_property(self.accent_bar, "blink", state)

    def _apply_task_elide(self):
        available = max(TASK_ELIDE_MIN_WIDTH, self.task_label.width() - TASK_ELIDE_PADDING)
        fm = QFontMetrics(self.task_label.font())
        self.task_label.setText(fm.elidedText(self._task_text, Qt.ElideRight, available))

    def enterEvent(self, event):
        self._hovered = True
        self._sync_hover_actions()
        super().enterEvent(event)

    def leaveEvent(self, event):
        self._hovered = False
        self._sync_hover_actions()
        super().leaveEvent(event)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._apply_task_elide()

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self.clicked.emit(self.session)
        super().mousePressEvent(event)
