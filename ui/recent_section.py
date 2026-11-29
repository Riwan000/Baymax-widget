"""Collapsible "Recent" list of projects whose Claude Code session has ended."""

import time

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QFrame, QHBoxLayout, QLabel, QPushButton, QVBoxLayout

import status_store

# A double-click delivers two presses; each used to spawn its own terminal.
# Resuming takes a moment to show a window, so a quick second click on the
# same row looks like "nothing happened" and invites more - ignore repeats.
REPEAT_CLICK_IGNORE_SECONDS = 2.0


class RecentRow(QFrame):
    clicked = Signal(str)  # absolute project path

    def __init__(self, project, parent=None):
        super().__init__(parent)
        self.setObjectName("recentRow")
        self.setCursor(Qt.PointingHandCursor)
        self.path = project["path"]
        self._last_click_at = None
        # The full path is the only thing that tells two same-named folders
        # apart, so it lives in the tooltip rather than cluttering the row.
        self.setToolTip(f"{self.path}\nClick to resume (claude --continue)")

        layout = QHBoxLayout(self)
        layout.setContentsMargins(10, 5, 10, 5)
        layout.setSpacing(8)

        self.name_label = QLabel(project["name"])
        self.name_label.setObjectName("recentName")
        layout.addWidget(self.name_label, 1)

        self.time_label = QLabel("")
        self.time_label.setObjectName("recentTime")
        layout.addWidget(self.time_label)
        self.set_modified_at(project["modified_at"])

    def set_modified_at(self, modified_at):
        age = max(0, time.time() - modified_at)
        self.time_label.setText(status_store.format_relative(age))

    def _is_repeat_click(self):
        now = time.monotonic()
        if (
            self._last_click_at is not None
            and now - self._last_click_at < REPEAT_CLICK_IGNORE_SECONDS
        ):
            return True
        self._last_click_at = now
        return False

    def mousePressEvent(self, event):
        if event.button() == Qt.LeftButton and not self._is_repeat_click():
            self.clicked.emit(self.path)
        super().mousePressEvent(event)


class RecentSection(QFrame):
    project_clicked = Signal(str)
    expanded_changed = Signal(bool)

    def __init__(self, expanded=False, parent=None):
        super().__init__(parent)
        self.setObjectName("recentSection")
        self._expanded = bool(expanded)
        self._rows = []
        self._signature = None

        layout = QVBoxLayout(self)
        layout.setContentsMargins(0, 0, 0, 0)
        layout.setSpacing(4)

        self.header_button = QPushButton("")
        self.header_button.setObjectName("recentHeader")
        self.header_button.setCursor(Qt.PointingHandCursor)
        self.header_button.clicked.connect(self._toggle)
        layout.addWidget(self.header_button)

        self.body = QFrame()
        self.body_layout = QVBoxLayout(self.body)
        self.body_layout.setContentsMargins(0, 0, 0, 0)
        self.body_layout.setSpacing(4)
        layout.addWidget(self.body)

        self.setVisible(False)  # nothing to show until set_projects() finds some
        self._sync()

    @property
    def expanded(self):
        return self._expanded

    @property
    def rows(self):
        return list(self._rows)

    def set_projects(self, projects):
        """Rebuilds the rows only when the set of projects changed; otherwise
        just refreshes the relative times, since this runs on every 2s poll."""
        signature = tuple(p["path"] for p in projects)
        if signature != self._signature:
            self._signature = signature
            for row in self._rows:
                self.body_layout.removeWidget(row)
                row.deleteLater()
            self._rows = []
            for project in projects:
                row = RecentRow(project)
                row.clicked.connect(self.project_clicked)
                self.body_layout.addWidget(row)
                self._rows.append(row)
        else:
            for row, project in zip(self._rows, projects):
                row.set_modified_at(project["modified_at"])
        self.setVisible(bool(projects))
        self._sync()

    def set_expanded(self, expanded):
        self._expanded = bool(expanded)
        self._sync()

    def _toggle(self):
        self.set_expanded(not self._expanded)
        self.expanded_changed.emit(self._expanded)

    def _sync(self):
        arrow = "▾" if self._expanded else "▸"
        self.header_button.setText(f"{arrow} Recent ({len(self._rows)})")
        self.body.setVisible(self._expanded)
