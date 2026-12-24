"""Frameless, translucent, always-on-top window listing Claude Code sessions."""

import json
import sys
from pathlib import Path

from PySide6.QtCore import QEasingCurve, QPoint, QProcess, QPropertyAnimation, QRect, QSize, Qt, QTimer, Signal
from PySide6.QtGui import QIcon
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMenu,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

import aicredits_credits
import antigravity_quota
import claude_quota
import openrouter_credits
import recent_projects
import status_store
from ui.icons import make_icon, make_tool_monogram_pixmap
from ui.recent_section import RecentSection
from ui.session_row import SessionRow

WINDOW_STATE_PATH = status_store.STATUS_DIR / "_window.json"
DEFAULT_GEOMETRY = {"x": 100, "y": 100, "width": 340, "height": 110}
STYLE_PATH = Path(__file__).with_name("style.qss")
FOCUS_SCRIPT_PATH = Path(__file__).resolve().parent.parent / "focus_session.ps1"

# The Rafiq head beside the title, at the same size as the text it sits next
# to. Rendered through ui.avatar_portrait rather than ui/icons.make_icon
# because it has to be the avatar the user sees, not a second drawing of him
# that drifts the first time either one is edited.
HEADER_ICON_SIZE = 18
# Rendered once per (size, device ratio). Each render builds a throwaway
# AvatarWindow to reuse its draw code, and a window opened per header would
# both re-rasterise the art and, in tests, leave a trail of them behind.
_HEADER_ICON_CACHE = {}


def _header_rafiq_pixmap():
    """Renders the avatar's head at the screen's pixel density.

    A pixmap stamped 1.0 on a 2x display is upscaled by Qt and the pods turn
    to mush, so the art is drawn at the device ratio and labelled with it; Qt
    then maps it back to HEADER_ICON_SIZE logical pixels. Falls back to 1.0
    before a screen exists (headless tests), where the ratio is irrelevant.
    """
    from PySide6.QtCore import QRectF
    from PySide6.QtGui import QColor, QPainter, QPixmap, QRadialGradient

    from ui.avatar_portrait import _render_avatar_pixmap

    screen = QApplication.primaryScreen()
    ratio = screen.devicePixelRatio() if screen is not None else 1.0
    key = (HEADER_ICON_SIZE, ratio)
    cached = _HEADER_ICON_CACHE.get(key)
    if cached is not None:
        return cached

    side = max(1, int(round(HEADER_ICON_SIZE * ratio)))
    head = _render_avatar_pixmap(side)

    # The head is the same malachite as the header behind it, so at 18px its
    # outline dissolves and only the two screen eyes are left. A soft halo is
    # what separates the silhouette from the background - the web header gets
    # the same treatment from a CSS drop-shadow.
    canvas = QPixmap(side, side)
    canvas.fill(Qt.transparent)
    painter = QPainter(canvas)
    painter.setRenderHint(QPainter.Antialiasing, True)
    glow = QRadialGradient(side / 2.0, side / 2.0, side / 2.0)
    glow.setColorAt(0.0, QColor(0, 168, 107, 150))
    glow.setColorAt(0.65, QColor(0, 168, 107, 60))
    glow.setColorAt(1.0, QColor(0, 168, 107, 0))
    painter.setPen(Qt.NoPen)
    painter.setBrush(glow)
    painter.drawEllipse(0, 0, side, side)
    # Drawn at 88% so the halo has a ring of transparent pixels to fade into;
    # at full size it was clipped by the frame and read as a hard edge.
    inset = side * 0.06
    painter.drawPixmap(
        QRectF(inset, inset, side - 2 * inset, side - 2 * inset), head, QRectF(head.rect())
    )
    painter.end()
    canvas.setDevicePixelRatio(ratio)
    _HEADER_ICON_CACHE[key] = canvas
    return canvas


MIN_WINDOW_HEIGHT = 110
MAX_WINDOW_HEIGHT_RATIO = 0.8
MAX_WINDOW_HEIGHT_FALLBACK = 640
BLINK_INTERVAL_MS = 500
GEOMETRY_SAVE_DEBOUNCE_MS = 500
RESIZE_EDGE_MARGIN = 8


def load_window_geometry():
    try:
        data = json.loads(WINDOW_STATE_PATH.read_text(encoding="utf-8"))
        geometry = {**DEFAULT_GEOMETRY, **data}
    except (OSError, ValueError):
        geometry = dict(DEFAULT_GEOMETRY)
    return _clamp_to_screen(geometry)


def _clamp_to_screen(geometry):
    # A position saved while a second monitor was attached can land fully
    # off-screen once that monitor is gone - the window is then still
    # running, just invisible, with no on-screen affordance to drag it back.
    screen = QApplication.primaryScreen()
    if screen is None:
        return geometry
    avail = screen.availableGeometry()
    x = max(avail.x(), min(geometry["x"], avail.x() + avail.width() - geometry["width"]))
    y = max(avail.y(), min(geometry["y"], avail.y() + avail.height() - geometry["height"]))
    return {**geometry, "x": x, "y": y}


def save_window_geometry(geometry):
    try:
        status_store.STATUS_DIR.mkdir(parents=True, exist_ok=True)
        WINDOW_STATE_PATH.write_text(json.dumps(geometry), encoding="utf-8")
    except OSError:
        pass


def _apply_property(widget, name, value):
    if widget.property(name) == value:
        return
    widget.setProperty(name, value)
    widget.style().unpolish(widget)
    widget.style().polish(widget)


class DragHeader(QFrame):
    """Header bar that lets the user drag the frameless window by clicking it."""

    def __init__(self, window, parent=None):
        super().__init__(parent)
        self._window = window
        self._drag_offset = None

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton:
            self._drag_offset = event.globalPosition().toPoint() - self._window.pos()
        super().mousePressEvent(event)

    def mouseMoveEvent(self, event):
        if self._drag_offset is not None and event.buttons() & Qt.LeftButton:
            self._window.move(event.globalPosition().toPoint() - self._drag_offset)
        super().mouseMoveEvent(event)

    def mouseReleaseEvent(self, event):
        self._drag_offset = None
        super().mouseReleaseEvent(event)


def _apply_dwm_shadow(widget):
    """Best-effort Windows 11 rounded corners + subtle shadow for frameless windows."""
    if sys.platform != "win32":
        return
    try:
        import ctypes
        hwnd = int(widget.winId())
        if not hwnd:
            return
        dwmapi = ctypes.windll.dwmapi
        # DWMWA_WINDOW_CORNER_PREFERENCE = 33, DWMWCP_ROUND = 2
        pref = ctypes.c_int(2)
        dwmapi.DwmSetWindowAttribute(hwnd, 33, ctypes.byref(pref), ctypes.sizeof(pref))
    except Exception:
        pass


class MainWindow(QWidget):
    hidden_to_tray = Signal()
    permission_state_changed = Signal(bool)  # True while any session needs permission
    review_permissions_requested = Signal(list)  # list of waiting sessions
    token_warning = Signal(str, int)  # project, total tokens - fires once per session
    session_inactive = Signal(str)  # project - fires when a session is removed due to inactivity
    task_completed = Signal(object)  # session - fires when a session completes a task
    # Emitted from the quota/credits worker threads. A Signal is the thread
    # hop: connected to a slot on this QObject it is delivered as a queued call
    # on the GUI thread. QTimer.singleShot(0, fn) from a plain threading.Thread
    # was the first attempt and never fired - that thread has no event loop.
    claude_quota_changed = Signal()
    antigravity_quota_changed = Signal()
    openrouter_changed = Signal()
    aicredits_changed = Signal()
    skydive_requested = Signal()

    def __init__(self):
        super().__init__()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)

        geometry = load_window_geometry()
        self.setGeometry(
            geometry["x"], geometry["y"], geometry["width"], geometry["height"]
        )

        self._rows = {}
        self._token_warned = set()  # session_ids already notified past TOKEN_TIER_HIGH
        self._prev_statuses = {}  # session_id -> status for transition detection
        self._blink_on = False
        self._collapsed = bool(geometry.get("collapsed", False))
        self._compact = bool(geometry.get("compact", False))
        self._pending_sessions = []
        self._height_anim = None
        self._anchor_avatar = None
        self._recent_expanded = bool(geometry.get("recentExpanded", False))
        self._last_recent_sig = None
        self._last_fit_sig = None
        self._build_ui()
        self.setStyleSheet(STYLE_PATH.read_text(encoding="utf-8"))
        self._apply_collapsed_state()
        self._apply_compact_state()
        _apply_dwm_shadow(self)

        self._blink_timer = QTimer(self)
        self._blink_timer.timeout.connect(self._toggle_blink)

        # Debounce geometry persistence: a window drag fires moveEvent for
        # every pixel, which would mean dozens of file writes per second.
        self._geometry_save_timer = QTimer(self)
        self._geometry_save_timer.setSingleShot(True)
        self._geometry_save_timer.timeout.connect(self._persist_geometry)
        QApplication.instance().aboutToQuit.connect(self._persist_geometry)

        self.openrouter_changed.connect(self._update_openrouter_badge)
        self.aicredits_changed.connect(self._update_aicredits_badge)
        self.claude_quota_changed.connect(self._update_claude_quota_badge)
        self.antigravity_quota_changed.connect(self._update_antigravity_quota_badge)
        openrouter_credits.register_listener(self._on_openrouter_updated)
        aicredits_credits.register_listener(self._on_aicredits_updated)
        claude_quota.register_listener(self._on_claude_quota_updated)
        antigravity_quota.register_listener(self._on_antigravity_quota_updated)

        self.refresh()

    def _build_ui(self):
        root = QFrame(self)
        root.setObjectName("root")

        outer = QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.addWidget(root)

        layout = QVBoxLayout(root)
        layout.setContentsMargins(14, 12, 14, 10)
        layout.setSpacing(8)
        self._root_layout = layout

        header = DragHeader(self)
        header.setObjectName("header")
        self._header = header
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)
        header_layout.setSpacing(6)

        header_icon = QLabel()
        header_icon.setObjectName("headerIcon")
        header_icon.setFixedSize(QSize(HEADER_ICON_SIZE, HEADER_ICON_SIZE))
        header_icon.setPixmap(_header_rafiq_pixmap())
        header_layout.addWidget(header_icon)

        title = QLabel("AI Sessions")
        title.setObjectName("titleLabel")
        header_layout.addWidget(title)

        self.count_label = QLabel("")
        self.count_label.setObjectName("countLabel")
        header_layout.addWidget(self.count_label)

        header_layout.addStretch(1)

        density_button = QPushButton("")
        density_button.setObjectName("densityButton")
        density_button.setIcon(make_icon("density", "#7fbaa1", 13))
        density_button.setIconSize(QSize(13, 13))
        density_button.setFixedSize(22, 22)
        density_button.setCursor(Qt.PointingHandCursor)
        density_button.setToolTip("Toggle compact / detailed rows")
        density_button.clicked.connect(self._on_density_clicked)
        self.density_button = density_button
        header_layout.addWidget(density_button)

        skydive_button = QPushButton("")
        skydive_button.setObjectName("skydiveButton")
        skydive_button.setIcon(make_icon("assistant", "#7fbaa1", 13))
        skydive_button.setIconSize(QSize(13, 13))
        skydive_button.setFixedSize(22, 22)
        skydive_button.setCursor(Qt.PointingHandCursor)
        skydive_button.setToolTip("Open Screen Assistant (Ctrl+Alt+K)")
        skydive_button.clicked.connect(self.skydive_requested.emit)
        self.skydive_button = skydive_button
        header_layout.addWidget(skydive_button)

        collapse_button = QPushButton("")
        collapse_button.setObjectName("collapseButton")
        collapse_button.setIconSize(QSize(13, 13))
        collapse_button.setFixedSize(22, 22)
        collapse_button.setCursor(Qt.PointingHandCursor)
        collapse_button.clicked.connect(self._on_collapse_clicked)
        self.collapse_button = collapse_button
        header_layout.addWidget(collapse_button)

        hide_button = QPushButton("")
        hide_button.setObjectName("hideButton")
        hide_button.setIcon(make_icon("minus", "#7fbaa1", 13))
        hide_button.setIconSize(QSize(13, 13))
        hide_button.setFixedSize(22, 22)
        hide_button.setCursor(Qt.PointingHandCursor)
        hide_button.setToolTip("Hide to tray")
        hide_button.clicked.connect(self._on_hide_clicked)
        header_layout.addWidget(hide_button)

        layout.addWidget(header)

        # Sticky permission callout bar so waiting sessions can be reviewed in
        # one click straight from the widget without hunting for the avatar.
        self.permission_banner = QFrame()
        self.permission_banner.setObjectName("permissionBanner")
        banner_layout = QHBoxLayout(self.permission_banner)
        banner_layout.setContentsMargins(10, 6, 8, 6)
        banner_layout.setSpacing(8)
        self.permission_banner_label = QLabel("")
        self.permission_banner_label.setObjectName("permissionBannerLabel")
        banner_layout.addWidget(self.permission_banner_label, 1)
        self.permission_review_button = QPushButton("Review")
        self.permission_review_button.setObjectName("permissionReviewBtn")
        self.permission_review_button.setCursor(Qt.PointingHandCursor)
        self.permission_review_button.clicked.connect(self._on_review_permissions_clicked)
        banner_layout.addWidget(self.permission_review_button)
        self.permission_banner.setVisible(False)
        layout.addWidget(self.permission_banner)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAlwaysOff)

        self.list_container = QWidget()
        self.list_layout = QVBoxLayout(self.list_container)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(6)
        self.list_layout.addStretch(1)

        self.empty_label = QLabel("No active AI sessions")
        self.empty_label.setObjectName("emptyLabel")
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.list_layout.insertWidget(0, self.empty_label)

        # Sits right under the live rows (above the trailing stretch) so it
        # reads as "what you could resume" rather than floating at the bottom.
        self.recent_section = RecentSection(expanded=self._recent_expanded)
        self.recent_section.project_clicked.connect(self._on_recent_clicked)
        self.recent_section.expanded_changed.connect(self._on_recent_expanded_changed)
        self.list_layout.insertWidget(1, self.recent_section)

        self.scroll_area.setWidget(self.list_container)
        layout.addWidget(self.scroll_area, 1)

        # Bottom telemetry strip: keeps quota and credit badges out of the
        # narrow header so the title and window controls never crowd.
        self.telemetry_strip = QFrame()
        self.telemetry_strip.setObjectName("telemetryStrip")
        strip_layout = QHBoxLayout(self.telemetry_strip)
        strip_layout.setContentsMargins(6, 5, 6, 5)
        strip_layout.setSpacing(5)

        quota_button = QPushButton("...")
        quota_button.setObjectName("claudeQuotaBadge")
        quota_button.setIcon(make_icon("quota"))
        quota_button.setIconSize(QSize(12, 12))
        quota_button.setCursor(Qt.PointingHandCursor)
        quota_button.clicked.connect(self._on_claude_quota_clicked)
        quota_button.setToolTip("Claude plan usage (click to refresh)")
        quota_button.setVisible(False)
        self.claude_quota_button = quota_button
        strip_layout.addWidget(quota_button)

        antigravity_button = QPushButton("...")
        antigravity_button.setObjectName("antigravityQuotaBadge")
        antigravity_button.setIcon(QIcon(make_tool_monogram_pixmap("antigravity", 12)))
        antigravity_button.setIconSize(QSize(12, 12))
        antigravity_button.setCursor(Qt.PointingHandCursor)
        antigravity_button.clicked.connect(self._on_antigravity_quota_clicked)
        antigravity_button.setToolTip("Antigravity plan usage (click to refresh)")
        antigravity_button.setVisible(False)
        self.antigravity_quota_button = antigravity_button
        strip_layout.addWidget(antigravity_button)

        strip_layout.addStretch(1)

        credits_button = QPushButton("...")
        credits_button.setObjectName("openrouterBadge")
        credits_button.setIcon(make_icon("credits"))
        credits_button.setIconSize(QSize(12, 12))
        credits_button.setCursor(Qt.PointingHandCursor)
        credits_button.setContextMenuPolicy(Qt.CustomContextMenu)
        credits_button.customContextMenuRequested.connect(self._show_credits_context_menu)
        credits_button.clicked.connect(self._on_credits_clicked)
        credits_button.setToolTip("OpenRouter Balance (click to refresh, right-click for options)")
        self.credits_button = credits_button
        strip_layout.addWidget(credits_button)

        aicredits_button = QPushButton("₹ ...")
        aicredits_button.setObjectName("aicreditsBadge")
        aicredits_button.setCursor(Qt.PointingHandCursor)
        aicredits_button.setContextMenuPolicy(Qt.CustomContextMenu)
        aicredits_button.customContextMenuRequested.connect(self._show_aicredits_context_menu)
        aicredits_button.clicked.connect(self._on_aicredits_clicked)
        aicredits_button.setToolTip("AICredits balance (click to refresh, right-click for options)")
        self.aicredits_button = aicredits_button
        strip_layout.addWidget(aicredits_button)

        layout.addWidget(self.telemetry_strip)

    def _on_hide_clicked(self):
        self.hide()
        self.hidden_to_tray.emit()

    def _on_density_clicked(self):
        self.set_compact(not self._compact)

    def set_compact(self, compact):
        self._compact = bool(compact)
        self._apply_compact_state()
        self._fit_height_to_content()
        self._geometry_save_timer.start(GEOMETRY_SAVE_DEBOUNCE_MS)

    def _apply_compact_state(self):
        _apply_property(self.density_button, "compact", "true" if self._compact else "false")
        self.density_button.setToolTip(
            "Switch to detailed rows" if self._compact else "Switch to compact rows"
        )
        for row in self._rows.values():
            row.set_compact(self._compact)

    def _on_review_permissions_clicked(self):
        if self._pending_sessions:
            self.review_permissions_requested.emit(list(self._pending_sessions))

    def _on_collapse_clicked(self):
        self.set_collapsed(not self._collapsed)

    def set_collapsed(self, collapsed):
        self._collapsed = collapsed
        self._apply_collapsed_state()
        self._fit_height_to_content()
        self._geometry_save_timer.start(GEOMETRY_SAVE_DEBOUNCE_MS)

    def _apply_collapsed_state(self):
        self.scroll_area.setVisible(not self._collapsed)
        self._sync_telemetry_visibility()
        self._sync_permission_banner()
        icon_name = "chevron_right" if self._collapsed else "chevron_down"
        self.collapse_button.setIcon(make_icon(icon_name, "#7fbaa1", 13))
        self.collapse_button.setToolTip("Expand" if self._collapsed else "Collapse")

    def _sync_telemetry_visibility(self):
        if self._collapsed:
            self.telemetry_strip.setVisible(False)
            return
        any_visible = any(
            not b.isHidden()
            for b in (
                self.claude_quota_button,
                self.antigravity_quota_button,
                self.credits_button,
                self.aicredits_button,
            )
        )
        self.telemetry_strip.setVisible(any_visible)

    def _sync_permission_banner(self):
        count = len(self._pending_sessions)
        if count and not self._collapsed:
            noun = "session needs" if count == 1 else "sessions need"
            self.permission_banner_label.setText(f"{count} {noun} approval")
            self.permission_banner.setVisible(True)
        else:
            self.permission_banner.setVisible(False)

    def _on_row_clicked(self, session):
        if not FOCUS_SCRIPT_PATH.exists() or not session.shell_pid:
            return  # no recorded process to focus (e.g. a record from before this feature existed)

        QProcess.startDetached(
            "powershell.exe",
            [
                "-NoProfile",
                "-ExecutionPolicy", "Bypass",
                "-File", str(FOCUS_SCRIPT_PATH),
                "-ShellPid", str(session.shell_pid),
            ],
        )

    def refresh(self, sessions=None):
        if sessions is None:
            sessions = status_store.get_sessions()
        seen_ids = {s.session_id for s in sessions}

        for session_id in list(self._rows):
            if session_id not in seen_ids:
                row = self._rows.pop(session_id)
                self.list_layout.removeWidget(row)
                row.deleteLater()
                self._token_warned.discard(session_id)
                self._prev_statuses.pop(session_id, None)
                if row.session.age_seconds >= status_store.INACTIVE_TIMEOUT_SECONDS:
                    self.session_inactive.emit(row.session.project)

        for index, session in enumerate(sessions):
            row = self._rows.get(session.session_id)
            if row is None:
                row = SessionRow(session, compact=self._compact)
                row.clicked.connect(self._on_row_clicked)
                self._rows[session.session_id] = row
                self.list_layout.insertWidget(index, row)
            else:
                row.update_session(session)
                if self.list_layout.indexOf(row) != index:
                    self.list_layout.removeWidget(row)
                    self.list_layout.insertWidget(index, row)
            self._check_token_warning(session)
            self._check_task_completed(session)

        self.count_label.setText(self._count_text(sessions))
        self.empty_label.setVisible(not sessions)

        self._pending_sessions = [s for s in sessions if s.display_status == "permission"]
        needs_permission = bool(self._pending_sessions)
        self._sync_permission_banner()
        self._update_blink_timer(needs_permission)
        self.permission_state_changed.emit(needs_permission)
        self._update_openrouter_badge()
        self._update_aicredits_badge()
        self._update_claude_quota_badge()
        self._update_antigravity_quota_badge()
        self._sync_telemetry_visibility()
        recent_changed = self._refresh_recent(sessions)
        fit_sig = (len(sessions), bool(sessions), len(self._pending_sessions), self._compact, self._last_recent_sig)
        if fit_sig != self._last_fit_sig or recent_changed:
            self._last_fit_sig = fit_sig
            QTimer.singleShot(0, self._fit_height_to_content)
        return sessions

    def _refresh_recent(self, sessions):
        # Live sessions' folders are already rows above; listing them again as
        # "recent" would offer to resume something that is still running.
        live_paths = [s.cwd for s in sessions if s.cwd]
        projects = recent_projects.discover_recent_projects(exclude_paths=live_paths)
        sig = tuple((p["path"], p["modified_at"]) for p in projects)
        if sig == self._last_recent_sig:
            return False
        self._last_recent_sig = sig
        self.recent_section.set_projects(projects)
        return True

    def _on_recent_clicked(self, path):
        recent_projects.resume_project(path)

    def _on_recent_expanded_changed(self, expanded):
        self._recent_expanded = expanded
        self._fit_height_to_content()
        self._geometry_save_timer.start(GEOMETRY_SAVE_DEBOUNCE_MS)

    def _on_claude_quota_updated(self, _data):
        # Called from the quota worker thread; widgets may only be touched on
        # the GUI thread, so hand off through a signal (queued across threads).
        self.claude_quota_changed.emit()

    def _update_claude_quota_badge(self):
        data = claude_quota.get_quota()
        status = data.get("status")
        limits = data.get("limits") or []
        button = self.claude_quota_button

        if status in ("no_credentials", "api_key_mode") or status == "uninitialized":
            # Nothing to show: not logged in via a subscription, or no answer yet.
            button.setVisible(False)
            return

        if status == "unauthorized":
            button.setText("re-login")
            button.setToolTip(
                "Claude login expired - the plan usage can't be read.\n"
                "Run `claude` and log in again, then click to retry."
            )
            _apply_property(button, "tier", "warn")
            button.setVisible(True)
            return

        if status == "rate_limited" and not limits:
            button.setText("rate limited")
            button.setToolTip(
                "Claude is rate-limiting usage checks (HTTP 429).\n"
                "Not a login or plan problem - retrying automatically in a few minutes.\n"
                "Click to retry now."
            )
            _apply_property(button, "tier", "warn")
            button.setVisible(True)
            return

        if status == "error" and not limits:
            button.setText("error")
            err_msg = data.get("error") or "Failed to fetch plan usage"
            button.setToolTip(f"Claude plan usage error: {err_msg}\nClick to retry.")
            _apply_property(button, "tier", "critical")
            button.setVisible(True)
            return

        # "ok", or "error" with the previous limits still worth showing.
        formatted = data.get("formatted") or "Claude"
        button.setText(formatted)
        stale = status == "error"
        button.setToolTip(self._quota_tooltip(data, limits, stale))
        _apply_property(button, "tier", data.get("tier", "normal"))
        button.setVisible(True)

    def _quota_tooltip(self, data, limits, stale):
        plan = data.get("plan")
        lines = [f"Claude plan usage ({plan})" if plan else "Claude plan usage"]
        for limit in limits:
            line = f"{limit.get('label', limit.get('key', '?'))}: {limit.get('used_percent', 0):.0f}%"
            reset = claude_quota.format_reset(limit.get("resets_at"))
            if reset:
                line += f" - {reset}"
            lines.append(line)
        if stale:
            err_msg = data.get("error") or "refresh failed"
            lines.append(f"\nStale: {err_msg}")
        lines.append("\nClick to refresh")
        return "\n".join(lines)

    def _on_claude_quota_clicked(self):
        claude_quota.get_quota(force=True)
        QTimer.singleShot(1000, self._update_claude_quota_badge)

    def _on_antigravity_quota_updated(self, _data):
        # Worker-thread callback; see claude_quota_changed for why a signal.
        self.antigravity_quota_changed.emit()

    def _update_antigravity_quota_badge(self):
        data = antigravity_quota.get_quota()
        status = data.get("status")
        models = data.get("models") or []
        button = self.antigravity_quota_button

        if status in ("no_server", "uninitialized") or (status == "ok" and not models):
            # Antigravity isn't running (or hasn't answered yet): nothing true to show.
            button.setVisible(False)
            return

        if status == "unauthorized":
            button.setText("re-auth")
            button.setToolTip(
                "Antigravity quota could not be read (token rejected).\n"
                "Open Antigravity or click to retry."
            )
            _apply_property(button, "tier", "warn")
            button.setVisible(True)
            return

        if status == "error" and not models:
            button.setText("error")
            err_msg = data.get("error") or "Failed to fetch Antigravity quota"
            button.setToolTip(f"Antigravity plan usage error: {err_msg}\nClick to retry.")
            _apply_property(button, "tier", "critical")
            button.setVisible(True)
            return

        # "ok", or "error" with the previous numbers still worth showing.
        button.setText(data.get("formatted") or "AG")
        stale = status == "error"
        button.setToolTip(self._antigravity_quota_tooltip(data, stale))
        _apply_property(button, "tier", data.get("tier", "normal"))
        button.setVisible(True)

    def _antigravity_quota_tooltip(self, data, stale):
        plan = data.get("plan")
        lines = [f"Antigravity plan usage ({plan})" if plan else "Antigravity plan usage"]
        worst = data.get("worst_remaining_fraction")
        if isinstance(worst, (int, float)):
            used = (1.0 - worst) * 100.0
            lines.append(f"Worst model: {used:.1f}% used ({worst * 100:.1f}% left)")
        models = data.get("models") or []
        if models:
            tightest = min(models, key=lambda m: m.get("remaining_fraction", 1.0))
            lines.append(f"Tightest: {tightest.get('label', '?')}")
        credits = data.get("credits") if isinstance(data.get("credits"), dict) else {}
        for key, label in (("prompt", "Prompt credits"), ("flow", "Flow credits")):
            row = credits.get(key) if isinstance(credits.get(key), dict) else None
            if row and (row.get("available") is not None or row.get("monthly") is not None):
                avail = row.get("available")
                monthly = row.get("monthly")
                avail_txt = "?" if avail is None else str(avail)
                monthly_txt = "?" if monthly is None else str(monthly)
                lines.append(f"{label}: {avail_txt} / {monthly_txt}")
        reset = antigravity_quota.format_reset(data.get("next_reset"))
        if reset:
            lines.append(f"Resets: {reset}")
        if stale:
            err_msg = data.get("error") or "refresh failed"
            lines.append(f"\nStale: {err_msg}")
        lines.append("\nClick to refresh")
        return "\n".join(lines)

    def _on_antigravity_quota_clicked(self):
        antigravity_quota.get_quota(force=True)
        QTimer.singleShot(1000, self._update_antigravity_quota_badge)

    def _on_openrouter_updated(self, _data):
        # Worker-thread callback; see claude_quota_changed for why a signal.
        self.openrouter_changed.emit()

    def _update_openrouter_badge(self):
        data = openrouter_credits.get_credits()
        status = data.get("status")
        formatted = data.get("formatted", "...")
        tier = data.get("tier", "normal")
        remaining = data.get("remaining")
        total = data.get("total_credits")
        usage = data.get("total_usage")

        if status == "ok" and remaining is not None:
            self.credits_button.setText(formatted)
            tooltip = (
                f"OpenRouter Credits: {formatted}\n"
                f"Remaining: {openrouter_credits.format_currency(remaining)}\n"
                f"Total Usage: {openrouter_credits.format_currency(usage)}\n"
                f"Total Purchased: {openrouter_credits.format_currency(total)}\n\n"
                "Left-click to refresh • Right-click for options"
            )
            self.credits_button.setToolTip(tooltip)
            _apply_property(self.credits_button, "tier", tier)
            self.credits_button.setVisible(True)
        elif status == "no_key":
            self.credits_button.setText("OpenRouter")
            self.credits_button.setToolTip("No OpenRouter API key found.\nClick to configure.")
            _apply_property(self.credits_button, "tier", "warn")
            self.credits_button.setVisible(True)
        elif status == "error":
            self.credits_button.setText("Error")
            err_msg = data.get("error", "Failed to fetch credits")
            self.credits_button.setToolTip(f"OpenRouter error: {err_msg}\nClick to retry.")
            _apply_property(self.credits_button, "tier", "critical")
            self.credits_button.setVisible(True)
        else:
            self.credits_button.setText("...")
            self.credits_button.setToolTip("Fetching OpenRouter balance...")
            self.credits_button.setVisible(True)

    def _on_credits_clicked(self):
        self.credits_button.setText("...")
        openrouter_credits.get_credits(force=True)
        QTimer.singleShot(1000, self._update_openrouter_badge)

    def _credit_menu(self):
        """Context menu shared by the OpenRouter and AICredits badges (styled in style.qss)."""
        return QMenu(self)

    def _show_credits_context_menu(self, pos):
        menu = self._credit_menu()
        refresh_act = menu.addAction(make_icon("refresh"), "Refresh Balance")
        open_act = menu.addAction(make_icon("external"), "Open OpenRouter Dashboard")
        menu.addSeparator()
        key_act = menu.addAction(make_icon("key"), "Set API Key...")

        action = menu.exec(self.credits_button.mapToGlobal(pos))
        if action == refresh_act:
            self._on_credits_clicked()
        elif action == open_act:
            import os
            os.startfile("https://openrouter.ai/credits")
        elif action == key_act:
            self._prompt_set_api_key()

    def _prompt_set_api_key(self):
        curr_key = openrouter_credits.get_api_key()
        masked = f"{curr_key[:8]}...{curr_key[-4:]}" if len(curr_key) > 12 else ""
        new_key, ok = QInputDialog.getText(
            self,
            "OpenRouter API Key",
            f"Enter your OpenRouter API key:\n(Current: {masked or 'None'})",
        )
        if ok and new_key.strip():
            openrouter_credits.save_api_key(new_key.strip())
            openrouter_credits.get_credits(force=True)
            self._update_openrouter_badge()

    def _on_aicredits_updated(self, _data):
        # Worker-thread callback; see claude_quota_changed for why a signal.
        self.aicredits_changed.emit()

    def _update_aicredits_badge(self):
        data = aicredits_credits.get_credits()
        status = data.get("status")
        button = self.aicredits_button

        if status in ("ok", "partial"):
            balance = data.get("balance_inr")
            button.setText(data.get("formatted") if balance is not None else "₹ —")
            button.setToolTip(self._aicredits_tooltip(data))
            _apply_property(button, "tier", data.get("tier", "normal"))
        elif status == "no_key":
            # Keep the header narrow for anyone who doesn't use AICredits; the
            # tray menu still links to the dashboard and the key dialog.
            button.setToolTip("No AICredits key found.")
            button.setVisible(False)
        elif status == "error":
            button.setText("₹ Error")
            err_msg = data.get("error") or "Failed to fetch balance"
            button.setToolTip(f"AICredits error: {err_msg}\nClick to retry.")
            _apply_property(button, "tier", "critical")
        else:
            button.setText("₹ ...")
            button.setToolTip("Fetching AICredits balance...")

    def _aicredits_tooltip(self, data):
        lines = ["AICredits (billed in INR)"]
        balance = data.get("balance_inr")
        if balance is not None:
            lines.append(f"Balance: {aicredits_credits.format_currency(balance)}")
        if data.get("spend_inr") is not None:
            spent = f"Spend: {aicredits_credits.format_currency(data['spend_inr'])}"
            if data.get("spend_today_inr") is not None:
                spent += f" (today {aicredits_credits.format_currency(data['spend_today_inr'])})"
            lines.append(spent)
        if data.get("requests") is not None:
            requests_line = f"Requests: {int(data['requests']):,}"
            if data.get("requests_today") is not None:
                requests_line += f" (today {int(data['requests_today']):,})"
            lines.append(requests_line)
        if data.get("tokens") is not None:
            lines.append(f"Tokens: {int(data['tokens']):,}")
        if data.get("status") == "partial":
            lines.append("\nSpend and requests need a management key (akm-...)\nwith the usage:read scope.")
        elif data.get("error"):
            lines.append(f"\nNote: {data['error']}")
        lines.append("\nLeft-click to refresh • Right-click for options")
        return "\n".join(lines)

    def _on_aicredits_clicked(self):
        if aicredits_credits.get_credits().get("status") == "no_key":
            self._prompt_set_aicredits_key()
            return
        self.aicredits_button.setText("₹ ...")
        aicredits_credits.get_credits(force=True)
        QTimer.singleShot(1000, self._update_aicredits_badge)

    def _show_aicredits_context_menu(self, pos):
        menu = self._credit_menu()
        refresh_act = menu.addAction(make_icon("refresh"), "Refresh Balance")
        open_act = menu.addAction(make_icon("external"), "Open AICredits Dashboard")
        menu.addSeparator()
        key_act = menu.addAction(make_icon("key"), "Set Management Key...")

        action = menu.exec(self.aicredits_button.mapToGlobal(pos))
        if action == refresh_act:
            self._on_aicredits_clicked()
        elif action == open_act:
            import os
            os.startfile("https://aicredits.in/dashboard")
        elif action == key_act:
            self._prompt_set_aicredits_key()

    def _prompt_set_aicredits_key(self):
        key, _kind = aicredits_credits.get_api_key()
        masked = f"{key[:8]}...{key[-4:]}" if len(key) > 12 else ""
        new_key, ok = QInputDialog.getText(
            self,
            "AICredits Management Key",
            "Enter your AICredits management key (akm-...):\n"
            "(Dashboard → Management API → scopes wallet:read, usage:read)\n"
            f"Current: {masked or 'None'}",
        )
        if ok and new_key.strip():
            aicredits_credits.save_api_key(new_key.strip())
            aicredits_credits.get_credits(force=True)
            self._update_aicredits_badge()

    def _check_task_completed(self, session):
        """Emits task_completed when a session transitions from running to finished,
        provided turn_duration meets or exceeds DEFAULT_NOTIFICATION_THRESHOLD_SECONDS."""
        prev = self._prev_statuses.get(session.session_id)
        if prev == "running" and session.status == "finished":
            threshold = getattr(
                status_store, "DEFAULT_NOTIFICATION_THRESHOLD_SECONDS", 5.0
            )
            if session.turn_duration >= threshold:
                self.task_completed.emit(session)
        self._prev_statuses[session.session_id] = session.status

    def _check_token_warning(self, session):
        """Emits token_warning once per session the first time its cumulative
        context size crosses TOKEN_TIER_HIGH, never again for that session
        (even if the total keeps climbing) - the pill color already tracks
        further growth, so re-notifying on every poll would just be noise.
        Keyed off context_window - the latest turn's prompt size - rather than
        context_tokens, which for OpenCode is the running total across every
        turn: a value that climbs into the millions just from being used and
        would fire this once per poll-cycle on the wrong number. The window is
        the figure that actually approaches the model's limit. For Claude and
        Antigravity the two are identical."""
        if session.session_id in self._token_warned:
            return
        window = session.context_window or session.context_tokens
        if window >= status_store.TOKEN_TIER_HIGH:
            self._token_warned.add(session.session_id)
            self.token_warning.emit(session.project, window)

    def _update_blink_timer(self, needs_blink):
        if needs_blink and not self._blink_timer.isActive():
            self._blink_timer.start(BLINK_INTERVAL_MS)
        elif not needs_blink and self._blink_timer.isActive():
            self._blink_timer.stop()
            self._blink_on = False

    def _count_text(self, sessions):
        if not sessions:
            return ""
        running = sum(1 for s in sessions if s.display_status == "running")
        needs_permission = sum(1 for s in sessions if s.display_status == "permission")
        parts = []
        if needs_permission:
            parts.append(f"{needs_permission} needs permission")
        if running:
            parts.append(f"{running} running")
        return f"({', '.join(parts)})" if parts else ""

    def _toggle_blink(self):
        self._blink_on = not self._blink_on
        for row in self._rows.values():
            row.set_blink(self._blink_on)

    def _max_window_height(self):
        screen = self.screen() or QApplication.primaryScreen()
        if screen is not None:
            return int(screen.availableGeometry().height() * MAX_WINDOW_HEIGHT_RATIO)
        return MAX_WINDOW_HEIGHT_FALLBACK

    def set_anchor_avatar(self, avatar):
        self._anchor_avatar = avatar

    def position_above(self, x, y, width=190):
        self._fit_height_to_content()
        center_x = x + (width // 2)
        screen = QApplication.screenAt(QPoint(int(center_x), int(y))) or self.screen() or QApplication.primaryScreen()
        avail = screen.availableGeometry() if screen else None

        target_w = self.width()
        target_h = self.height()

        target_x = center_x - (target_w // 2)
        target_y = y - target_h - 8  # clearance above avatar

        if avail is not None:
            target_x = max(avail.x() + 10, min(target_x, avail.x() + avail.width() - target_w - 10))
            target_y = max(avail.y() + 10, target_y)

        self.move(int(target_x), int(target_y))

    def _fit_height_to_content(self, animate=False):
        self.list_layout.invalidate()
        self.list_layout.activate()
        margins = self._root_layout.contentsMargins()
        spacing = self._root_layout.spacing()
        header_height = self._header.sizeHint().height() + margins.top() + margins.bottom()

        if self._collapsed:
            target_height = header_height
        else:
            content_height = self.list_layout.sizeHint().height()
            extra = 0
            if not self.permission_banner.isHidden():
                extra += self.permission_banner.sizeHint().height() + spacing
            if not self.telemetry_strip.isHidden():
                extra += self.telemetry_strip.sizeHint().height() + spacing
            target_height = header_height + spacing + content_height + extra
            target_height = max(MIN_WINDOW_HEIGHT, min(target_height, self._max_window_height()))

        current = self.geometry()
        if target_height != current.height():
            delta = target_height - current.height()
            new_y = current.y() - delta if (self._anchor_avatar and self._anchor_avatar.isVisible()) else current.y()
            target_rect = QRect(current.x(), new_y, current.width(), target_height)
            if animate and self.isVisible():
                if self._height_anim is not None:
                    self._height_anim.stop()
                anim = QPropertyAnimation(self, b"geometry", self)
                anim.setDuration(140)
                anim.setEasingCurve(QEasingCurve.OutCubic)
                anim.setStartValue(current)
                anim.setEndValue(target_rect)
                self._height_anim = anim
                anim.start()
            else:
                self.setGeometry(target_rect)

    def mousePressEvent(self, event):
        # The auto-height logic owns the vertical dimension, but width is
        # still the user's: dragging the left/right window edge starts a
        # native horizontal resize (this replaced the QSizeGrip, which
        # fought the auto-height by resizing both dimensions).
        if event.button() == Qt.LeftButton and self.windowHandle() is not None:
            x = event.position().x()
            if x <= RESIZE_EDGE_MARGIN:
                self.windowHandle().startSystemResize(Qt.LeftEdge)
                return
            if x >= self.width() - RESIZE_EDGE_MARGIN:
                self.windowHandle().startSystemResize(Qt.RightEdge)
                return
        super().mousePressEvent(event)

    def moveEvent(self, event):
        super().moveEvent(event)
        self._geometry_save_timer.start(GEOMETRY_SAVE_DEBOUNCE_MS)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._geometry_save_timer.start(GEOMETRY_SAVE_DEBOUNCE_MS)

    def _persist_geometry(self):
        geo = self.geometry()
        save_window_geometry(
            {
                "x": geo.x(),
                "y": geo.y(),
                "width": geo.width(),
                "height": geo.height(),
                "collapsed": self._collapsed,
                "compact": self._compact,
                "recentExpanded": self._recent_expanded,
            }
        )
