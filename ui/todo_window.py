"""Frameless to-do list window, styled to match the sessions window.

Reuses ui/style.qss object names (root / header / titleLabel / hideButton) so it
reads as one more Rafiq panel rather than a bolted-on app. All state lives in
companion.todo.TodoManager; this file only renders it and forwards clicks.
"""

from pathlib import Path

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QApplication,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QLineEdit,
    QPushButton,
    QScrollArea,
    QVBoxLayout,
    QWidget,
)

from companion.todo import get_todo_manager
from ui.main_window import DragHeader

STYLE_PATH = Path(__file__).with_name("style.qss")

RECURRENCE_CHOICES = ["", "daily", "weekdays", "weekly"]


class TodoRow(QFrame):
    """One task: checkbox, title, badges, and a small action cluster."""

    toggled = Signal(int)
    starred = Signal(int)
    dropped = Signal(int)

    def __init__(self, item, parent=None):
        super().__init__(parent)
        self.setObjectName("todoRow")
        self._item = item

        layout = QHBoxLayout(self)
        layout.setContentsMargins(8, 6, 8, 6)
        layout.setSpacing(6)

        check = QPushButton("\u2713" if item["status"] == "done" else "")
        check.setObjectName("todoCheck")
        check.setFixedSize(18, 18)
        check.setCursor(Qt.PointingHandCursor)
        check.clicked.connect(lambda: self.toggled.emit(item["id"]))
        layout.addWidget(check)

        title = QLabel(item["title"])
        title.setObjectName("todoTitle")
        title.setWordWrap(True)
        layout.addWidget(title, 1)

        badges = []
        if item["project"]:
            badges.append(item["project"])
        if item["carry_count"]:
            badges.append(f"carried {item['carry_count']}x")
        if item["recurrence"]:
            badges.append(item["recurrence"])
        if badges:
            badge = QLabel(" · ".join(badges))
            badge.setObjectName("todoBadge")
            layout.addWidget(badge)

        if item["is_must_win"]:
            self.setProperty("mustWin", True)
            star_text = "\u2605"  # filled star: priority task
        else:
            star_text = "\u2606"  # hollow star: click to mark as priority
        star = QPushButton(star_text)
        star.setObjectName("todoStar")
        star.setFixedSize(18, 18)
        star.setCursor(Qt.PointingHandCursor)
        star.setToolTip("Mark as priority task" if not item["is_must_win"]
                        else "Priority task")
        star.clicked.connect(lambda: self.starred.emit(item["id"]))
        layout.addWidget(star)

        drop = QPushButton("\u00d7")
        drop.setObjectName("todoDrop")
        drop.setFixedSize(18, 18)
        drop.setCursor(Qt.PointingHandCursor)
        drop.setToolTip("Remove task")
        drop.clicked.connect(lambda: self.dropped.emit(item["id"]))
        layout.addWidget(drop)


class TodoWindow(QWidget):
    """The to-do panel. Hidden by default; the tray toggles it."""

    def __init__(self, manager=None):
        super().__init__()
        self.manager = manager or get_todo_manager()
        self.setWindowFlags(Qt.FramelessWindowHint | Qt.WindowStaysOnTopHint | Qt.Tool)
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.resize(360, 420)
        self._drag_offset = None
        self._build_ui()
        self.setStyleSheet(STYLE_PATH.read_text(encoding="utf-8"))
        self.manager.todos_changed.connect(self.refresh)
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

        header = DragHeader(self)
        header.setObjectName("header")
        header_layout = QHBoxLayout(header)
        header_layout.setContentsMargins(0, 0, 0, 0)

        title = QLabel("Tasks")
        title.setObjectName("titleLabel")
        header_layout.addWidget(title)

        self.count_label = QLabel("")
        self.count_label.setObjectName("countLabel")
        header_layout.addWidget(self.count_label)
        header_layout.addStretch(1)

        add_button = QPushButton("+ Add")
        add_button.setObjectName("todoAdd")
        add_button.setCursor(Qt.PointingHandCursor)
        add_button.clicked.connect(self.prompt_add)
        header_layout.addWidget(add_button)

        hide_button = QPushButton("\u2013")
        hide_button.setObjectName("hideButton")
        hide_button.setFixedSize(22, 22)
        hide_button.setCursor(Qt.PointingHandCursor)
        hide_button.clicked.connect(self.hide)
        header_layout.addWidget(hide_button)

        layout.addWidget(header)

        # Inline task input styled as part of the frameless panel instead of a
        # jarring OS modal dialog. Shown when the user clicks + Add.
        self.input_frame = QFrame()
        self.input_frame.setObjectName("todoInputFrame")
        input_layout = QHBoxLayout(self.input_frame)
        input_layout.setContentsMargins(6, 2, 4, 2)
        input_layout.setSpacing(4)
        self.task_input = QLineEdit()
        self.task_input.setObjectName("todoInput")
        self.task_input.setPlaceholderText("New task… (Enter to save, Esc to cancel)")
        self.task_input.returnPressed.connect(self._submit_inline_add)
        input_layout.addWidget(self.task_input, 1)
        cancel_input_btn = QPushButton("\u00d7")
        cancel_input_btn.setObjectName("todoDrop")
        cancel_input_btn.setFixedSize(20, 20)
        cancel_input_btn.setCursor(Qt.PointingHandCursor)
        cancel_input_btn.setToolTip("Cancel")
        cancel_input_btn.clicked.connect(self._hide_inline_add)
        input_layout.addWidget(cancel_input_btn)
        self.input_frame.setVisible(False)
        layout.addWidget(self.input_frame)

        self.scroll_area = QScrollArea()
        self.scroll_area.setWidgetResizable(True)
        self.scroll_area.setHorizontalScrollBarPolicy(Qt.ScrollBarAlwaysOff)
        self.scroll_area.setVerticalScrollBarPolicy(Qt.ScrollBarAsNeeded)

        self.list_container = QWidget()
        self.list_layout = QVBoxLayout(self.list_container)
        self.list_layout.setContentsMargins(0, 0, 0, 0)
        self.list_layout.setSpacing(6)

        self.empty_label = QLabel("No open tasks. Select + Add to create one.")
        self.empty_label.setObjectName("emptyLabel")
        self.empty_label.setAlignment(Qt.AlignCenter)
        self.empty_label.setWordWrap(True)
        self.list_layout.addWidget(self.empty_label)
        self.list_layout.addStretch(1)

        self.scroll_area.setWidget(self.list_container)
        layout.addWidget(self.scroll_area, 1)

    # --- rendering ---------------------------------------------------------

    def refresh(self):
        self.manager.carry_over()
        items = self.manager.list_todos()

        # Clear everything but the trailing stretch and empty label placeholder.
        while self.list_layout.count():
            child = self.list_layout.takeAt(0)
            widget = child.widget()
            if widget is not None and widget is not self.empty_label:
                widget.deleteLater()

        self.empty_label.setVisible(not items)
        self.count_label.setText(f"{len(items)} open" if items else "")

        insert_at = 1  # after the empty label
        for item in items:
            row = TodoRow(item)
            row.toggled.connect(self.manager.complete)
            row.starred.connect(self._on_starred)
            row.dropped.connect(self.manager.drop)
            self.list_layout.insertWidget(insert_at, row)
            insert_at += 1
        self.list_layout.addStretch(1)

    def _on_starred(self, todo_id):
        # Clicking the star of the current must-win clears it; otherwise it
        # becomes the pick. Mirrors the store's single-star rule in the UI.
        current = [t for t in self.manager.list_todos() if t["id"] == todo_id]
        if current and current[0]["is_must_win"]:
            self.manager.set_must_win(None)
        else:
            self.manager.set_must_win(todo_id)

    # --- adding ------------------------------------------------------------

    def prompt_add(self):
        """Reveals the inline task field and focuses it for fast capture."""
        self.input_frame.setVisible(True)
        self.task_input.clear()
        self.task_input.setFocus()
        return True

    def _submit_inline_add(self):
        text = self.task_input.text().strip()
        if text:
            self.manager.add(text)
        self._hide_inline_add()

    def _hide_inline_add(self):
        self.task_input.clear()
        self.input_frame.setVisible(False)

    def keyPressEvent(self, event):
        if event.key() == Qt.Key_Escape and self.input_frame.isVisible():
            self._hide_inline_add()
            return
        super().keyPressEvent(event)

    # --- window chrome -----------------------------------------------------

    def show_and_raise(self):
        self.refresh()
        self.showNormal()
        self.raise_()
        self.activateWindow()


def quick_capture():
    """Adds a task with no window in the way, for the global hotkey.

    The dialog still needs a parent widget to be modal; TodoWindow's manager is
    a singleton so the item shows up in the panel as soon as it is opened."""
    win = _quick_capture_window()
    return win.prompt_add()


_quick_window = None


def _quick_capture_window():
    global _quick_window
    if _quick_window is None:
        _quick_window = TodoWindow()
    return _quick_window
