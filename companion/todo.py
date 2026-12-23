"""Todo list manager for Rafiq.

A thin service layer over the todo functions in companion.brain.memory, so the
UI never touches SQL directly (the same split as focus_timer.py -> sensor.py).

Two things live here rather than in the UI:

- The markdown mirror. SQLite stays the source of truth because the UI and the
  session-link poller write from two threads; a markdown file serving as the
  database would lose writes on a collision. But the knowledge hub only indexes
  files, so after every change the items are re-exported to
  companion/data/notes/todo.md, which knowledge.get_markdown_notes_dirs() already
  scans. The export is one-way: hand-editing todo.md will be overwritten.

- Carry-over. Rolling yesterday's leftovers onto today has to happen once per
  day no matter how many times the poller runs, so the guard lives in
  memory.carry_over_open_items (last_carried_date) and this just calls it.
"""

import logging
import os
from datetime import datetime
from pathlib import Path
from typing import Optional

from PySide6.QtCore import QObject, Signal

from companion import config as user_config
from companion.brain import knowledge, memory

logger = logging.getLogger("rafiq.todo")

DEFAULT_RECAP_TIME = "18:30"
DEFAULT_HOTKEY = "ctrl+alt+t"


def get_todo_config(config_path=None):
    """Reads the optional \"todo\" section of config.json, always returning a
    fully-populated dict so callers never juggle missing keys.

    The feature is opt-in, like proactive: an absent or malformed section leaves
    it disabled rather than showing an empty list the user never asked for."""
    cfg = user_config.load_raw_config(config_path)
    section = cfg.get("todo") if isinstance(cfg, dict) else None
    if not isinstance(section, dict):
        section = {}
    markdown_path = section.get("markdown_path")
    return {
        "enabled": bool(section.get("enabled", False)),
        "markdown_path": str(markdown_path) if markdown_path else "",
        "recap_time": str(section.get("recap_time") or DEFAULT_RECAP_TIME),
        "quick_capture_hotkey": str(
            section.get("quick_capture_hotkey") or DEFAULT_HOTKEY
        ),
    }


class TodoManager(QObject):
    """Qt-facing wrapper around the todo store. One process-wide instance."""

    todos_changed = Signal()

    def __init__(self, db_path=None, notes_dir=None, markdown_path=None):
        super().__init__()
        self.db_path = db_path or memory.DB_PATH
        # Default to the notes hub so the brain indexes the mirror; overridable
        # for tests, which must never write into the real notes folder.
        self.notes_dir = Path(notes_dir) if notes_dir else knowledge.DEFAULT_NOTES_DIR
        # config.json may point the mirror elsewhere (e.g. into an Obsidian
        # vault); when unset we fall back to the notes hub above.
        self._markdown_path = Path(markdown_path) if markdown_path else None

    # --- reads -------------------------------------------------------------

    def list_todos(self, date_str=None, status="open"):
        """Open items for a day (or all days when date_str is None)."""
        return memory.get_todos(status=status, date_str=date_str, db_path=self.db_path)

    def summary(self):
        """done/open/carried counts for today, for the end-of-day recap."""
        return memory.todo_day_summary(db_path=self.db_path)

    def todos_for_project(self, project):
        """Open items whose project matches a live session's project."""
        return memory.todos_for_project(project, db_path=self.db_path)

    # --- writes ------------------------------------------------------------

    def add(self, title, project="", recurrence=""):
        title = (title or "").strip()
        if not title:
            return None
        todo_id = memory.add_todo(
            title, project=project, recurrence=recurrence, db_path=self.db_path
        )
        self._after_change()
        return todo_id

    def complete(self, todo_id):
        changed = memory.complete_todo(todo_id, db_path=self.db_path)
        if changed:
            self._after_change()
        return changed

    def drop(self, todo_id):
        changed = memory.drop_todo(todo_id, db_path=self.db_path)
        if changed:
            self._after_change()
        return changed

    def set_must_win(self, todo_id):
        memory.set_must_win(todo_id, db_path=self.db_path)
        self._after_change()

    def carry_over(self):
        """Roll open items onto today. Safe to call on every poll; the store
        guards against double-counting within a day."""
        moved = memory.carry_over_open_items(db_path=self.db_path)
        if moved:
            self._after_change(emit=False)
        return moved

    # --- markdown mirror ---------------------------------------------------

    def mirror_path(self):
        return self._markdown_path or (self.notes_dir / "todo.md")

    def export_markdown(self):
        """Rewrites todo.md from the store. Never raises: a failed mirror must
        not break the widget, the brain just misses the update until next time."""
        try:
            text = self._render_markdown()
            target = self.mirror_path()
            target.parent.mkdir(parents=True, exist_ok=True)
            # Same-folder temp + os.replace, so a reader (the knowledge scanner
            # or Obsidian) never sees a half-written file.
            temp = target.with_name(f".{target.name}.tmp")
            temp.write_text(text, encoding="utf-8", newline="\n")
            os.replace(temp, target)
            return target
        except Exception:
            logger.exception("Todo markdown mirror failed")
            return None

    def _render_markdown(self):
        today = datetime.now().strftime("%Y-%m-%d")
        open_items = memory.get_todos(status="open", db_path=self.db_path)
        done_today = [
            t
            for t in memory.get_todos(status="done", db_path=self.db_path)
            if (t.get("completed_at") or "").startswith(today)
        ]

        lines = [
            "# To-Do",
            "",
            f"_Mirrored by Rafiq on {today}. Edits here are overwritten; "
            "change tasks in the widget._",
            "",
        ]

        must_win = [t for t in open_items if t["is_must_win"]]
        rest = [t for t in open_items if not t["is_must_win"]]

        lines.append("## Must win")
        lines.append("")
        if must_win:
            for t in must_win:
                lines.append(self._item_line(t))
        else:
            lines.append("- _none picked yet_")
        lines.append("")

        lines.append("## Open")
        lines.append("")
        if rest:
            for t in rest:
                lines.append(self._item_line(t))
        else:
            lines.append("- _nothing open_")
        lines.append("")

        recurring = [t for t in open_items if t["recurrence"]]
        if recurring:
            lines.append("## Recurring")
            lines.append("")
            for t in recurring:
                lines.append(f"- ({t['recurrence']}) {t['title']}")
            lines.append("")

        lines.append("## Done today")
        lines.append("")
        if done_today:
            for t in done_today:
                lines.append(f"- [x] {t['title']}")
        else:
            lines.append("- _nothing yet_")
        lines.append("")

        return "\n".join(lines)

    @staticmethod
    def _item_line(t):
        bits = [f"- [ ] {t['title']}"]
        if t["project"]:
            bits.append(f"· project: {t['project']}")
        if t["carry_count"]:
            bits.append(f"· carried {t['carry_count']}x")
        if t["recurrence"]:
            bits.append(f"· {t['recurrence']}")
        return " ".join(bits)

    # --- internals ---------------------------------------------------------

    def _after_change(self, emit=True):
        """Mirror to markdown, then tell the UI. Emitting after the export means
        a listener that re-reads todos sees the store already consistent."""
        self.export_markdown()
        if emit:
            self.todos_changed.emit()


_todo_manager_instance: Optional[TodoManager] = None


def get_todo_manager() -> TodoManager:
    global _todo_manager_instance
    if _todo_manager_instance is None:
        cfg = get_todo_config()
        md_path = cfg["markdown_path"]
        if md_path:
            md_path = str(Path(md_path).expanduser())
        _todo_manager_instance = TodoManager(markdown_path=md_path or None)
    return _todo_manager_instance
