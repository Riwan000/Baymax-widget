"""Offscreen render tests for the Qt layer (MainWindow, SessionRow, tray icon).

These run against the "offscreen" Qt platform plugin, so no window ever
appears; they cover widget construction, row lifecycle, task elision, the
permission blink/signal plumbing, and tray icon colors.
"""

import json
import os
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import pytest
from PySide6.QtGui import QColor
from PySide6.QtWidgets import QApplication

import status_store


@pytest.fixture(scope="session")
def qapp():
    app = QApplication.instance() or QApplication([])
    yield app


@pytest.fixture
def status_dir(tmp_path, monkeypatch):
    directory = tmp_path / "widget-status"
    directory.mkdir()
    monkeypatch.setattr(status_store, "STATUS_DIR", directory)
    import ui.main_window as main_window_module

    monkeypatch.setattr(
        main_window_module, "WINDOW_STATE_PATH", directory / "_window.json"
    )
    return directory


@pytest.fixture
def make_window(qapp, status_dir):
    """Builds MainWindows and guarantees they're torn down between tests."""
    from ui.main_window import MainWindow

    windows = []

    def build():
        window = MainWindow()
        windows.append(window)
        return window

    yield build

    for window in windows:
        window.close()
        window.deleteLater()
    QApplication.processEvents()


def write_session(status_dir, session_id, status, age_seconds=0, **extra):
    now = time.time()
    payload = {
        "sessionId": session_id,
        "project": extra.pop("project", session_id),
        "cwd": f"C:/x/{session_id}",
        "task": extra.pop("task", "some task"),
        "status": status,
        "startedAt": now - age_seconds - 60,
        "updatedAt": now - age_seconds,
        **extra,
    }
    (status_dir / f"{session_id}.json").write_text(json.dumps(payload), encoding="utf-8")


def make_session(**overrides):
    now = time.time()
    fields = dict(
        session_id="s1",
        project="proj",
        cwd="C:/x/proj",
        task="short task",
        status="running",
        display_status="running",
        started_at=now - 60,
        updated_at=now,
        tool="claude",
    )
    fields.update(overrides)
    return status_store.Session(**fields)


class TestMainWindowRendering:
    def test_one_row_per_session_and_empty_label_hidden(self, status_dir, make_window):
        write_session(status_dir, "alpha", "running")
        write_session(status_dir, "beta", "idle")

        window = make_window()
        QApplication.processEvents()

        assert len(window._rows) == 2
        assert set(window._rows) == {"alpha", "beta"}
        assert not window.empty_label.isVisibleTo(window)
        assert "1 running" in window.count_label.text()

    def test_empty_state_shows_placeholder(self, status_dir, make_window):
        window = make_window()
        QApplication.processEvents()

        assert window._rows == {}
        assert window.empty_label.isVisibleTo(window)
        assert window.count_label.text() == ""

    def test_header_shows_the_rafiq_head(self, status_dir, make_window):
        from PySide6.QtWidgets import QLabel

        from ui.main_window import HEADER_ICON_SIZE

        window = make_window()
        QApplication.processEvents()

        icons = [
            label
            for label in window._header.findChildren(QLabel)
            if label.objectName() == "headerIcon"
        ]
        assert len(icons) == 1
        assert not icons[0].pixmap().isNull()
        assert icons[0].width() == HEADER_ICON_SIZE
        # It leads the header, ahead of the "AI Sessions" title.
        header_layout = window._header.layout()
        assert header_layout.itemAt(0).widget() is icons[0]

    def test_row_removed_when_session_file_disappears(self, status_dir, make_window):
        write_session(status_dir, "alpha", "running")
        window = make_window()
        assert "alpha" in window._rows

        (status_dir / "alpha.json").unlink()
        window.refresh()
        QApplication.processEvents()

        assert window._rows == {}
        assert window.empty_label.isVisibleTo(window)

    def test_height_grows_with_more_rows(self, status_dir, make_window):
        write_session(status_dir, "one", "running")
        window = make_window()
        window.show()
        QApplication.processEvents()
        window._fit_height_to_content()
        height_one = window.height()

        for name in ("two", "three", "four"):
            write_session(status_dir, name, "running")
        window.refresh()
        QApplication.processEvents()
        window._fit_height_to_content()

        assert window.height() > height_one


class TestCollapse:
    def test_starts_expanded_by_default(self, status_dir, make_window):
        window = make_window()
        assert window._collapsed is False
        assert window.scroll_area.isVisibleTo(window)
        assert not window.collapse_button.icon().isNull()
        assert window.collapse_button.toolTip() == "Collapse"

    def test_collapse_hides_list_and_shrinks_height(self, status_dir, make_window):
        write_session(status_dir, "one", "running")
        write_session(status_dir, "two", "running")
        window = make_window()
        window.show()
        QApplication.processEvents()
        window._fit_height_to_content()
        expanded_height = window.height()

        window.set_collapsed(True)
        QApplication.processEvents()

        assert window._collapsed is True
        assert not window.scroll_area.isVisibleTo(window)
        assert window.collapse_button.toolTip() == "Expand"
        assert window.height() < expanded_height

    def test_expand_restores_list_and_height(self, status_dir, make_window):
        write_session(status_dir, "one", "running")
        window = make_window()
        window.show()
        QApplication.processEvents()
        window._fit_height_to_content()
        expanded_height = window.height()

        window.set_collapsed(True)
        QApplication.processEvents()
        window.set_collapsed(False)
        QApplication.processEvents()

        assert window._collapsed is False
        assert window.scroll_area.isVisibleTo(window)
        assert window.height() == expanded_height

    def test_collapse_button_click_toggles_state(self, status_dir, make_window):
        window = make_window()
        window.show()
        QApplication.processEvents()

        window.collapse_button.click()
        assert window._collapsed is True

        window.collapse_button.click()
        assert window._collapsed is False

    def test_collapsed_state_persists_across_restart(self, status_dir, make_window):
        window = make_window()
        window.show()
        QApplication.processEvents()
        window.set_collapsed(True)
        window._persist_geometry()

        window2 = make_window()
        assert window2._collapsed is True
        assert not window2.scroll_area.isVisibleTo(window2)

    def test_refresh_keeps_working_while_collapsed(self, status_dir, make_window):
        window = make_window()
        window.set_collapsed(True)

        write_session(status_dir, "alpha", "permission", alert="needs approval")
        window.refresh()
        QApplication.processEvents()

        assert "alpha" in window._rows
        assert "needs permission" in window.count_label.text()


class TestPermissionState:
    def test_signal_tracks_permission_sessions(self, status_dir, make_window):
        write_session(status_dir, "alpha", "running")
        window = make_window()

        received = []
        window.permission_state_changed.connect(received.append)

        window.refresh()
        assert received == [False]

        write_session(status_dir, "beta", "permission", alert="Bash needs approval")
        window.refresh()
        assert received == [False, True]

        (status_dir / "beta.json").unlink()
        window.refresh()
        assert received == [False, True, False]

    def test_permission_row_shows_alert_and_blinks(self, qapp):
        from ui.session_row import SessionRow

        session = make_session(
            status="permission",
            display_status="permission",
            alert="Claude needs your permission to run Bash",
        )
        row = SessionRow(session)
        row.resize(400, 48)
        row.show()
        QApplication.processEvents()

        assert row.task_label.text().startswith("Claude needs your permission")

        row.set_blink(True)
        assert row.accent_bar.property("blink") == "on"
        row.set_blink(False)
        assert row.accent_bar.property("blink") == "off"
        row.deleteLater()

    def test_non_permission_row_never_blinks(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session())
        row.set_blink(True)
        assert row.accent_bar.property("blink") == "off"
        row.deleteLater()


class TestCurrentToolDisplay:
    def test_tool_detail_overrides_task_text(self, qapp):
        from ui.session_row import SessionRow

        session = make_session(task="do the thing", current_tool_detail="Reading README.md")
        row = SessionRow(session)
        row.resize(400, 48)
        row.show()
        QApplication.processEvents()

        assert row.task_label.text() == "Reading README.md"
        row.deleteLater()

    def test_permission_alert_still_wins_over_tool_detail(self, qapp):
        from ui.session_row import SessionRow

        session = make_session(
            status="permission",
            display_status="permission",
            alert="Claude needs your permission to run Bash",
            current_tool_detail="Running rm -rf /",
        )
        row = SessionRow(session)
        row.resize(400, 48)
        row.show()
        QApplication.processEvents()

        assert row.task_label.text().startswith("Claude needs your permission")
        row.deleteLater()

    def test_no_tool_detail_falls_back_to_task(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(task="plain task"))
        row.resize(400, 48)
        row.show()
        QApplication.processEvents()

        assert row.task_label.text() == "plain task"
        row.deleteLater()


class TestPersonalityDisplay:
    def test_running_with_no_tool_yet_shows_processing(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(status="running", display_status="running"))
        assert row.personality_label.text() == "Processing"
        row.deleteLater()

    def test_running_with_edit_tool_shows_editing(self, qapp):
        from ui.session_row import SessionRow

        session = make_session(
            status="running", display_status="running", current_tool="Edit"
        )
        row = SessionRow(session)
        assert row.personality_label.text() == "Editing"
        row.deleteLater()

    def test_unknown_tool_falls_back_to_working(self, qapp):
        from ui.session_row import SessionRow

        session = make_session(
            status="running", display_status="running", current_tool="SomeFutureTool"
        )
        row = SessionRow(session)
        assert row.personality_label.text() == "Working"
        row.deleteLater()

    def test_idle_shows_idle_tag(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(status="idle", display_status="idle"))
        assert row.personality_label.text() == "Idle"
        row.deleteLater()

    def test_finished_shows_completed_tag(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(status="finished", display_status="finished"))
        assert row.personality_label.text() == "Completed"
        row.deleteLater()

    def test_permission_shows_no_personality_tag(self, qapp):
        from ui.session_row import SessionRow

        session = make_session(
            status="permission",
            display_status="permission",
            alert="Claude needs your permission to run Bash",
            current_tool="Bash",
        )
        row = SessionRow(session)
        assert row.personality_label.text() == ""
        row.deleteLater()

    def test_stale_shows_no_personality_tag(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(status="running", display_status="stale"))
        assert row.personality_label.text() == ""
        row.deleteLater()

    def test_project_label_ignores_language_icon(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(project="widget", language_icon="🐍"))
        assert row.project_label.text() == "widget"
        row.deleteLater()

    def test_project_label_plain_when_no_language_icon(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(project="widget"))
        assert row.project_label.text() == "widget"
        row.deleteLater()

    def test_running_with_antigravity_tools(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(
            make_session(status="running", display_status="running", current_tool="replace_file_content")
        )
        assert row.personality_label.text() == "Editing"
        row.deleteLater()

        row2 = SessionRow(
            make_session(status="running", display_status="running", current_tool="run_command")
        )
        assert row2.personality_label.text() == "Running"
        row2.deleteLater()

        row3 = SessionRow(
            make_session(status="running", display_status="running", current_tool="view_file")
        )
        assert row3.personality_label.text() == "Reading"
        row3.deleteLater()

        row4 = SessionRow(
            make_session(status="running", display_status="running", current_tool="invoke_subagent")
        )
        assert row4.personality_label.text() == "Delegating"
        row4.deleteLater()


class TestToolBadge:
    def test_claude_badge(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(tool="claude"))
        assert row.tool_badge_label.pixmap() is not None
        assert not row.tool_badge_label.pixmap().isNull()
        assert "[Claude]" in row.toolTip()
        row.deleteLater()

    def test_antigravity_badge(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(tool="antigravity"))
        assert row.tool_badge_label.pixmap() is not None
        assert not row.tool_badge_label.pixmap().isNull()
        assert "[Antigravity]" in row.toolTip()
        row.deleteLater()

    def test_opencode_badge(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(tool="opencode"))
        assert not row.tool_badge_label.pixmap().isNull()
        assert "[Opencode]" in row.toolTip()
        row.deleteLater()

    def test_fallback_tool_badge(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(tool="windsurf"))
        assert row.tool_badge_label.text() == ""
        assert row.tool_badge_label.pixmap() is not None
        assert not row.tool_badge_label.pixmap().isNull()
        assert "[Windsurf]" in row.toolTip()
        row.deleteLater()


class TestTokenPill:
    def test_no_tokens_hides_pill(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session())
        assert row.token_label.isVisibleTo(row) is False
        row.deleteLater()

    def test_below_warn_threshold_has_default_tier(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(tokens_in=1000, tokens_out=500))
        assert row.token_label.property("tokenTier") == ""
        row.deleteLater()

    def test_warn_tier_at_100k(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(tokens_in=100_000, tokens_out=0))
        assert row.token_label.property("tokenTier") == "warn"
        row.deleteLater()

    def test_high_tier_at_150k(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(tokens_in=150_000, tokens_out=0))
        assert row.token_label.property("tokenTier") == "high"
        row.deleteLater()

    def test_critical_tier_at_200k(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(tokens_in=200_000, tokens_out=0))
        assert row.token_label.property("tokenTier") == "critical"
        row.deleteLater()


class TestTokenWarningNotification:
    def test_fires_once_when_session_crosses_threshold(self, status_dir, make_window):
        write_session(status_dir, "alpha", "running", project="example-project",
                      contextTokens=10_000)
        window = make_window()

        received = []
        window.token_warning.connect(lambda project, total: received.append((project, total)))

        write_session(status_dir, "alpha", "running", project="example-project",
                      contextTokens=151_300)
        window.refresh()

        assert received == [("example-project", 151_300)]

    def test_does_not_refire_on_subsequent_refreshes(self, status_dir, make_window):
        write_session(status_dir, "alpha", "running", contextTokens=10_000)
        window = make_window()

        received = []
        window.token_warning.connect(lambda project, total: received.append((project, total)))

        write_session(status_dir, "alpha", "running", contextTokens=151_300)
        window.refresh()
        window.refresh()
        window.refresh()

        assert len(received) == 1

    def test_does_not_fire_below_threshold(self, status_dir, make_window):
        write_session(status_dir, "alpha", "running", contextTokens=10_000)
        window = make_window()

        received = []
        window.token_warning.connect(lambda project, total: received.append((project, total)))
        window.refresh()

        assert received == []

    def test_does_not_fire_on_large_single_turn_alone(self, status_dir, make_window):
        # A single huge turn (e.g. reading one large file) shouldn't trip
        # this warning - only the cumulative context size should.
        write_session(status_dir, "alpha", "running",
                      tokens={"input": 200_000, "output": 0})
        window = make_window()

        received = []
        window.token_warning.connect(lambda project, total: received.append((project, total)))
        window.refresh()

        assert received == []

    def test_forgets_session_once_it_disappears(self, status_dir, make_window):
        write_session(status_dir, "alpha", "running", contextTokens=151_300)
        window = make_window()
        assert "alpha" in window._token_warned

        (status_dir / "alpha.json").unlink()
        window.refresh()

        assert "alpha" not in window._token_warned


class TestInactiveSessionNotification:
    def test_fires_notification_when_session_crosses_inactivity_threshold(
        self, status_dir, make_window, monkeypatch
    ):
        now = time.time()
        monkeypatch.setattr(time, "time", lambda: now)

        write_session(status_dir, "alpha", "running", project="my-project", age_seconds=0)
        window = make_window()
        assert "alpha" in window._rows

        received = []
        window.session_inactive.connect(received.append)

        # 15 minutes and 5 seconds pass in real time
        monkeypatch.setattr(time, "time", lambda: now + status_store.INACTIVE_TIMEOUT_SECONDS + 5)
        window.refresh()

        assert received == ["my-project"]
        assert "alpha" not in window._rows
        assert not (status_dir / "alpha.json").exists()

    def test_does_not_fire_notification_when_session_ended_normally(
        self, status_dir, make_window
    ):
        write_session(status_dir, "alpha", "running", project="my-project", age_seconds=0)
        window = make_window()
        assert "alpha" in window._rows

        received = []
        window.session_inactive.connect(received.append)

        # Normal SessionEnd hook deletes the file while it was recently active
        (status_dir / "alpha.json").unlink()
        window.refresh()

        assert received == []
        assert "alpha" not in window._rows

    def test_already_inactive_sessions_do_not_fire_notification_on_startup(
        self, status_dir, make_window
    ):
        write_session(
            status_dir,
            "old",
            "finished",
            project="old-project",
            age_seconds=status_store.INACTIVE_TIMEOUT_SECONDS + 60,
        )
        window = make_window()

        received = []
        window.session_inactive.connect(received.append)
        window.refresh()

        assert received == []
        assert window._rows == {}
        assert not (status_dir / "old.json").exists()

    def test_multiple_inactive_sessions_fire_notifications(
        self, status_dir, make_window, monkeypatch
    ):
        now = time.time()
        monkeypatch.setattr(time, "time", lambda: now)

        write_session(status_dir, "s1", "running", project="project-1", age_seconds=0)
        write_session(status_dir, "s2", "idle", project="project-2", age_seconds=0)
        window = make_window()
        assert len(window._rows) == 2

        received = []
        window.session_inactive.connect(received.append)

        monkeypatch.setattr(time, "time", lambda: now + status_store.INACTIVE_TIMEOUT_SECONDS + 10)
        window.refresh()

        assert sorted(received) == ["project-1", "project-2"]
        assert len(window._rows) == 0

    def test_session_activity_resets_inactivity_timer(
        self, status_dir, make_window, monkeypatch
    ):
        now = time.time()
        monkeypatch.setattr(time, "time", lambda: now)

        write_session(status_dir, "alpha", "running", project="my-project", age_seconds=0)
        window = make_window()

        received = []
        window.session_inactive.connect(received.append)

        # 10 minutes pass (under 15m), and a new tool update happens
        now_10m = now + 10 * 60
        monkeypatch.setattr(time, "time", lambda: now_10m)
        write_session(status_dir, "alpha", "running", project="my-project", age_seconds=0)
        window.refresh()

        assert received == []
        assert "alpha" in window._rows

        # Another 10 minutes pass (total 20m from start, but only 10m from last update)
        monkeypatch.setattr(time, "time", lambda: now_10m + 10 * 60)
        window.refresh()
        assert received == []
        assert "alpha" in window._rows

        # 6 more minutes pass (16m from last update) -> now it times out
        monkeypatch.setattr(time, "time", lambda: now_10m + 16 * 60)
        window.refresh()
        assert received == ["my-project"]
        assert "alpha" not in window._rows


class TestContextPill:
    def test_no_context_hides_pill(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session())
        assert row.context_label.isVisibleTo(row) is False
        row.deleteLater()

    def test_shows_formatted_context_total(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(context_tokens=82_000))
        assert row.context_label.text() == "82k ctx"
        assert row.context_label.isVisibleTo(row) is True
        row.deleteLater()

    def test_below_warn_threshold_has_default_tier(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(context_tokens=1_000))
        assert row.context_label.property("tokenTier") == ""
        row.deleteLater()

    def test_warn_tier_at_100k(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(context_tokens=100_000))
        assert row.context_label.property("tokenTier") == "warn"
        row.deleteLater()

    def test_critical_tier_at_200k(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(context_tokens=200_000))
        assert row.context_label.property("tokenTier") == "critical"
        row.deleteLater()

    def test_tooltip_includes_context_line(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(context_tokens=82_000))
        assert "Context window (latest turn): 82,000 tokens" in row.toolTip()
        row.deleteLater()

    def test_tooltip_omits_context_line_when_absent(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session())
        assert "Context" not in row.toolTip()
        row.deleteLater()

    def test_cumulative_pill_hidden_when_window_matches_total(self, qapp):
        # Hook rows report the same figure for both, so a second pill would
        # just restate the first.
        from ui.session_row import SessionRow

        row = SessionRow(make_session(context_tokens=82_000, context_window=82_000))
        assert row.session_total_label.isVisibleTo(row) is False
        row.deleteLater()

    def test_cumulative_pill_shown_when_window_differs(self, qapp):
        # OpenCode rows: 3.1M summed across turns, ~100k in the current one.
        from ui.session_row import SessionRow

        row = SessionRow(make_session(context_tokens=3_100_000, context_window=105_000))
        assert row.context_label.text() == "105k ctx"
        assert row.session_total_label.text() == "Σ 3.1M"
        assert row.session_total_label.isVisibleTo(row) is True
        tooltip = row.toolTip()
        assert "Context window (latest turn): 105,000 tokens" in tooltip
        assert "Context so far (all turns): 3,100,000 tokens" in tooltip
        row.deleteLater()

    def test_window_falls_back_to_total_when_unset(self, qapp):
        # A row persisted before context_window existed still shows a pill.
        from ui.session_row import SessionRow

        row = SessionRow(make_session(context_tokens=82_000))
        assert row.context_label.text() == "82k ctx"
        assert row.session_total_label.isVisibleTo(row) is False
        row.deleteLater()


class TestModelPill:
    def test_no_model_hides_pill(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session())
        assert row.model_label.isVisibleTo(row) is False
        row.deleteLater()

    def test_shows_short_model_label(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(model="claude-sonnet-5-20250929"))
        assert row.model_label.text() == "Sonnet 5"
        assert row.model_label.isVisibleTo(row) is True
        row.deleteLater()

    def test_tooltip_includes_raw_model_id(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(model="claude-opus-4-8"))
        assert "Model: claude-opus-4-8" in row.toolTip()
        row.deleteLater()

    def test_tooltip_omits_model_line_when_absent(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session())
        assert "Model:" not in row.toolTip()
        row.deleteLater()


class TestTaskElision:
    LONG_TASK = "implement the extremely long task description that cannot possibly fit " * 3

    def test_narrow_row_elides_and_wide_row_recovers(self, qapp):
        from ui.session_row import SessionRow

        row = SessionRow(make_session(task=self.LONG_TASK))
        row.show()

        row.resize(160, 48)
        QApplication.processEvents()
        narrow_text = row.task_label.text()
        assert narrow_text.endswith("…")
        assert len(narrow_text) < len(self.LONG_TASK)

        row.resize(900, 48)
        QApplication.processEvents()
        wide_text = row.task_label.text()
        assert len(wide_text) > len(narrow_text)
        row.deleteLater()


class TestQuitIfIdle:
    def test_quits_when_no_sessions_remain(self, status_dir):
        import app as app_module

        class FakeApp:
            def __init__(self):
                self.quit_called = False

            def quit(self):
                self.quit_called = True

        fake_app = FakeApp()
        app_module.quit_if_idle(fake_app)

        assert fake_app.quit_called is True

    def test_does_not_quit_while_sessions_remain(self, status_dir):
        import app as app_module

        write_session(status_dir, "alpha", "running")

        class FakeApp:
            def __init__(self):
                self.quit_called = False

            def quit(self):
                self.quit_called = True

        fake_app = FakeApp()
        app_module.quit_if_idle(fake_app)

        assert fake_app.quit_called is False


class TestTrayIcon:
    def test_colors_reflect_state(self, qapp):
        import app as app_module

        for color in (app_module.TRAY_COLOR_OK, app_module.TRAY_COLOR_PERMISSION):
            icon = app_module.make_tray_icon(color)
            image = icon.pixmap(64, 64).toImage()
            assert image.pixelColor(32, 32) == QColor(color)

    def test_default_is_ok_color(self, qapp):
        import app as app_module

        image = app_module.make_tray_icon().pixmap(64, 64).toImage()
        assert image.pixelColor(32, 32) == QColor(app_module.TRAY_COLOR_OK)


class TestTaskCompletedNotification:
    def test_emits_when_session_transitions_running_to_finished_above_threshold(
        self, status_dir, make_window
    ):
        write_session(status_dir, "s1", "running")
        window = make_window()
        received = []
        window.task_completed.connect(received.append)

        window.refresh()
        assert received == []

        write_session(status_dir, "s1", "finished", turnDuration=6.0)
        window.refresh()

        assert len(received) == 1
        assert received[0].session_id == "s1"
        assert received[0].turn_duration == 6.0

    def test_does_not_emit_when_duration_below_threshold(
        self, status_dir, make_window
    ):
        write_session(status_dir, "s1", "running")
        window = make_window()
        received = []
        window.task_completed.connect(received.append)

        window.refresh()
        assert received == []

        write_session(status_dir, "s1", "finished", turnDuration=2.5)
        window.refresh()

        assert received == []

    def test_does_not_emit_if_session_was_already_finished(
        self, status_dir, make_window
    ):
        write_session(status_dir, "s1", "finished", turnDuration=10.0)
        window = make_window()
        received = []
        window.task_completed.connect(received.append)

        window.refresh()
        assert received == []

    def test_does_not_re_emit_on_subsequent_refreshes(
        self, status_dir, make_window
    ):
        write_session(status_dir, "s1", "running")
        window = make_window()
        received = []
        window.task_completed.connect(received.append)

        write_session(status_dir, "s1", "finished", turnDuration=8.0)
        window.refresh()
        assert len(received) == 1

        window.refresh()
        assert len(received) == 1


def quota_result(**overrides):
    result = {
        "status": "ok",
        "plan": "Max 5x",
        "limits": [
            {"key": "five_hour", "label": "5h", "used_percent": 62.0, "resets_at": time.time() + 8040},
            {"key": "seven_day", "label": "7d", "used_percent": 31.0, "resets_at": None},
        ],
        "formatted": "5h 62% · 7d 31%",
        "tier": "normal",
        "error": None,
        "last_updated": time.time(),
    }
    result.update(overrides)
    return result


class TestClaudeQuotaBadge:
    def build(self, make_window, monkeypatch, result):
        import claude_quota

        monkeypatch.setattr(claude_quota, "get_quota", lambda force=False: result)
        window = make_window()
        window.show()
        QApplication.processEvents()
        return window

    def test_ok_shows_formatted_text_and_tier(self, make_window, monkeypatch):
        window = self.build(make_window, monkeypatch, quota_result(tier="warn"))
        button = window.claude_quota_button
        assert button.isVisibleTo(window)
        assert not button.icon().isNull()
        assert button.text() == "5h 62% · 7d 31%"
        assert button.property("tier") == "warn"

    def test_tooltip_lists_plan_and_every_limit(self, make_window, monkeypatch):
        window = self.build(make_window, monkeypatch, quota_result())
        tip = window.claude_quota_button.toolTip()
        assert "Max 5x" in tip
        assert "5h: 62%" in tip and "resets in" in tip
        assert "7d: 31%" in tip

    @pytest.mark.parametrize("status", ["no_credentials", "api_key_mode", "uninitialized"])
    def test_hidden_without_a_plan_quota(self, make_window, monkeypatch, status):
        window = self.build(make_window, monkeypatch, quota_result(status=status, limits=[]))
        assert not window.claude_quota_button.isVisibleTo(window)

    def test_unauthorized_shows_relogin_hint(self, make_window, monkeypatch):
        window = self.build(make_window, monkeypatch, quota_result(status="unauthorized"))
        button = window.claude_quota_button
        assert button.isVisibleTo(window)
        assert "re-login" in button.text()
        assert button.property("tier") == "warn"

    def test_error_keeps_previous_limits_and_notes_stale(self, make_window, monkeypatch):
        window = self.build(make_window, monkeypatch, quota_result(status="error", error="timeout"))
        button = window.claude_quota_button
        assert button.text() == "5h 62% · 7d 31%"
        assert "Stale" in button.toolTip() and "timeout" in button.toolTip()

    def test_rate_limited_without_limits_shows_backoff(self, make_window, monkeypatch):
        window = self.build(
            make_window, monkeypatch, quota_result(status="rate_limited", limits=[], error="rate_limited")
        )
        button = window.claude_quota_button
        assert button.text() == "rate limited"
        assert button.property("tier") == "warn"
        assert "429" in button.toolTip()

    def test_error_without_limits_shows_error(self, make_window, monkeypatch):
        window = self.build(
            make_window, monkeypatch, quota_result(status="error", limits=[], error="boom")
        )
        assert window.claude_quota_button.text() == "error"
        assert window.claude_quota_button.property("tier") == "critical"

    def test_click_forces_a_refresh(self, make_window, monkeypatch):
        import claude_quota

        calls = []
        monkeypatch.setattr(
            claude_quota, "get_quota", lambda force=False: calls.append(force) or quota_result()
        )
        window = make_window()
        calls.clear()
        window.claude_quota_button.click()
        assert calls[0] is True

    def test_refresh_tick_updates_badge(self, make_window, monkeypatch):
        import claude_quota

        state = {"result": quota_result(status="no_credentials", limits=[])}
        monkeypatch.setattr(claude_quota, "get_quota", lambda force=False: state["result"])
        window = make_window()
        window.show()
        assert not window.claude_quota_button.isVisibleTo(window)
        state["result"] = quota_result()
        window.refresh()
        assert window.claude_quota_button.isVisibleTo(window)


def antigravity_quota_result(**overrides):
    result = {
        "status": "ok",
        "plan": "Pro",
        "tier": "normal",
        "credits": {
            "prompt": {"available": 500, "monthly": 50000},
            "flow": {"available": 100, "monthly": 150000},
        },
        "models": [
            {
                "label": "Gemini Neon (High)",
                "model_id": "gemini-4-neon-high",
                "remaining_fraction": 0.964,
                "reset_time": "2026-12-21T16:03:14Z",
            },
        ],
        "worst_remaining_fraction": 0.964,
        "next_reset": "2099-01-01T00:00:00Z",
        "formatted": "4% used",
        "error": None,
        "last_updated": time.time(),
    }
    result.update(overrides)
    return result


class TestAntigravityQuotaBadge:
    def build(self, make_window, monkeypatch, result):
        import antigravity_quota

        monkeypatch.setattr(antigravity_quota, "get_quota", lambda force=False: result)
        window = make_window()
        window.show()
        QApplication.processEvents()
        return window

    def test_ok_shows_formatted_text_and_tier(self, make_window, monkeypatch):
        window = self.build(make_window, monkeypatch, antigravity_quota_result(tier="warn"))
        button = window.antigravity_quota_button
        assert button.isVisibleTo(window)
        assert not button.icon().isNull()
        assert button.text() == "4% used"
        assert button.property("tier") == "warn"

    def test_tooltip_lists_plan_models_credits_and_reset(self, make_window, monkeypatch):
        window = self.build(make_window, monkeypatch, antigravity_quota_result())
        tip = window.antigravity_quota_button.toolTip()
        assert "Pro" in tip
        assert "3.6% used" in tip and "96.4% left" in tip
        assert "Gemini Neon (High)" in tip
        assert "Prompt credits: 500 / 50000" in tip
        assert "Flow credits: 100 / 150000" in tip
        assert "resets in" in tip

    @pytest.mark.parametrize("status", ["no_server", "uninitialized"])
    def test_hidden_without_a_running_server(self, make_window, monkeypatch, status):
        window = self.build(make_window, monkeypatch,
                            antigravity_quota_result(status=status, models=[], formatted="no server"))
        assert not window.antigravity_quota_button.isVisibleTo(window)

    def test_hidden_when_ok_has_no_models(self, make_window, monkeypatch):
        window = self.build(make_window, monkeypatch,
                            antigravity_quota_result(models=[], worst_remaining_fraction=None))
        assert not window.antigravity_quota_button.isVisibleTo(window)

    def test_unauthorized_shows_reauth_hint(self, make_window, monkeypatch):
        window = self.build(make_window, monkeypatch,
                            antigravity_quota_result(status="unauthorized", models=[], error="http_401"))
        button = window.antigravity_quota_button
        assert button.isVisibleTo(window)
        assert "re-auth" in button.text()
        assert button.property("tier") == "warn"

    def test_error_keeps_previous_numbers_and_notes_stale(self, make_window, monkeypatch):
        window = self.build(make_window, monkeypatch,
                            antigravity_quota_result(status="error", error="unreachable"))
        button = window.antigravity_quota_button
        assert button.text() == "4% used"
        assert "Stale" in button.toolTip() and "unreachable" in button.toolTip()

    def test_error_without_models_shows_error(self, make_window, monkeypatch):
        window = self.build(make_window, monkeypatch,
                            antigravity_quota_result(status="error", models=[], error="boom"))
        button = window.antigravity_quota_button
        assert button.text() == "error"
        assert button.property("tier") == "critical"
        assert "boom" in button.toolTip()

    def test_click_forces_a_refresh(self, make_window, monkeypatch):
        import antigravity_quota

        calls = []
        monkeypatch.setattr(
            antigravity_quota, "get_quota",
            lambda force=False: calls.append(force) or antigravity_quota_result(),
        )
        window = make_window()
        calls.clear()
        window.antigravity_quota_button.click()
        assert calls[0] is True

    def test_refresh_tick_updates_badge(self, make_window, monkeypatch):
        import antigravity_quota

        state = {"result": antigravity_quota_result(status="no_server", models=[], formatted="no server")}
        monkeypatch.setattr(antigravity_quota, "get_quota", lambda force=False: state["result"])
        window = make_window()
        window.show()
        assert not window.antigravity_quota_button.isVisibleTo(window)
        state["result"] = antigravity_quota_result()
        window.refresh()
        assert window.antigravity_quota_button.isVisibleTo(window)


def recent_project(name, path=None, modified_at=None):
    return {
        "path": path or f"C:\\proj\\{name}",
        "name": name,
        "modified_at": modified_at or time.time() - 7200,
        "session_file": "x.jsonl",
    }


class TestRecentSection:
    def build(self, make_window, monkeypatch, projects):
        import recent_projects

        calls = []

        def fake(limit=5, projects_dir=None, exclude_paths=()):
            calls.append(list(exclude_paths))
            return projects

        monkeypatch.setattr(recent_projects, "discover_recent_projects", fake)
        window = make_window()
        window.show()
        QApplication.processEvents()
        return window, calls

    def test_hidden_when_no_projects(self, make_window, monkeypatch):
        window, _ = self.build(make_window, monkeypatch, [])
        assert not window.recent_section.isVisibleTo(window)

    def test_collapsed_by_default_with_count_in_header(self, make_window, monkeypatch):
        window, _ = self.build(make_window, monkeypatch, [recent_project("a"), recent_project("b")])
        section = window.recent_section
        assert section.isVisibleTo(window)
        assert section.header_button.text() == "▸ Recent (2)"
        assert not section.body.isVisibleTo(window)

    def test_expanding_shows_rows_with_name_time_and_path_tooltip(self, make_window, monkeypatch):
        window, _ = self.build(make_window, monkeypatch, [recent_project("alpha")])
        window.recent_section.header_button.click()
        row = window.recent_section.rows[0]
        assert window.recent_section.body.isVisibleTo(window)
        assert row.name_label.text() == "alpha"
        assert row.time_label.text() == "2h ago"
        assert "C:\\proj\\alpha" in row.toolTip()

    def test_expanded_state_persists_across_restart(self, make_window, monkeypatch):
        window, _ = self.build(make_window, monkeypatch, [recent_project("a")])
        window.recent_section.header_button.click()
        window._persist_geometry()
        window2 = make_window()
        assert window2.recent_section.expanded is True

    def test_live_session_cwds_are_passed_as_exclusions(self, status_dir, make_window, monkeypatch):
        write_session(status_dir, "live1", "running")
        _, calls = self.build(make_window, monkeypatch, [])
        assert ["C:/x/live1"] in calls

    def test_click_launches_resume_with_list_args(self, tmp_path, make_window, monkeypatch):
        import recent_projects

        project_dir = tmp_path / "my proj"
        project_dir.mkdir()
        window, _ = self.build(
            make_window, monkeypatch, [recent_project("my proj", path=str(project_dir))]
        )
        launched = []
        monkeypatch.setattr(
            recent_projects.subprocess, "Popen",
            lambda argv, **kwargs: launched.append((argv, kwargs)),
        )
        window.recent_section.header_button.click()
        window.recent_section.rows[0].clicked.emit(str(project_dir))

        argv, kwargs = launched[0]
        assert isinstance(argv, list)
        assert "shell" not in kwargs
        assert "--continue" in argv
        assert str(project_dir) in argv or kwargs.get("cwd") == str(project_dir)


class TestRepeatClickGuard:
    def click(self, row):
        from PySide6.QtCore import Qt
        from PySide6.QtTest import QTest

        QTest.mouseClick(row, Qt.LeftButton)

    def make_row(self, qapp, monkeypatch, clock):
        from types import SimpleNamespace

        import ui.recent_section as recent_section

        monkeypatch.setattr(
            recent_section, "time", SimpleNamespace(monotonic=lambda: clock[0], time=time.time)
        )
        row = recent_section.RecentRow(recent_project("a"))
        emitted = []
        row.clicked.connect(emitted.append)
        return row, emitted

    def test_double_click_emits_once(self, qapp, monkeypatch):
        row, emitted = self.make_row(qapp, monkeypatch, [100.0])
        self.click(row)
        self.click(row)
        assert emitted == [row.path]

    def test_click_after_the_window_emits_again(self, qapp, monkeypatch):
        import ui.recent_section as recent_section

        clock = [100.0]
        row, emitted = self.make_row(qapp, monkeypatch, clock)
        self.click(row)
        clock[0] += recent_section.REPEAT_CLICK_IGNORE_SECONDS + 0.1
        self.click(row)
        assert len(emitted) == 2


class TestQuotaListenerThreadHop:
    """The listeners run on worker threads, which have no Qt event loop, so
    QTimer.singleShot(0, fn) from them never fired."""

    def run_in_thread(self, fn):
        import threading

        thread = threading.Thread(target=fn)
        thread.start()
        thread.join()
        QApplication.processEvents()

    def test_claude_quota_listener_updates_on_gui_thread(self, make_window, monkeypatch):
        import threading

        import claude_quota

        window = make_window()
        seen = []

        def fake_get_quota(force=False):
            seen.append(threading.current_thread())
            return {"status": "uninitialized", "limits": []}

        monkeypatch.setattr(claude_quota, "get_quota", fake_get_quota)

        self.run_in_thread(lambda: window._on_claude_quota_updated({}))

        assert seen == [threading.main_thread()]

    def test_openrouter_listener_updates_on_gui_thread(self, make_window, monkeypatch):
        import threading

        import openrouter_credits

        window = make_window()
        seen = []

        def fake_get_credits(force=False):
            seen.append(threading.current_thread())
            return {"status": "no_key"}

        monkeypatch.setattr(openrouter_credits, "get_credits", fake_get_credits)

        self.run_in_thread(lambda: window._on_openrouter_updated({}))

        assert seen == [threading.main_thread()]


class TestResumeCommand:
    def test_uses_windows_terminal_when_available(self, monkeypatch):
        import recent_projects

        monkeypatch.setattr(recent_projects.shutil, "which", lambda name: "C:\\wt.exe")
        argv, kwargs = recent_projects.build_resume_command("C:\\p\\app")
        assert argv[:3] == ["C:\\wt.exe", "-d", "C:\\p\\app"]
        assert argv[-2:] == ["claude", "--continue"]
        assert kwargs == {}

    def test_falls_back_to_powershell_with_cwd(self, monkeypatch):
        import recent_projects

        monkeypatch.setattr(recent_projects.shutil, "which", lambda name: None)
        argv, kwargs = recent_projects.build_resume_command("C:\\p\\app")
        assert argv[0] == "powershell.exe"
        assert "C:\\p\\app" not in argv
        assert kwargs["cwd"] == "C:\\p\\app"

    def test_semicolon_path_never_reaches_wt_command_line(self, monkeypatch):
        import recent_projects

        monkeypatch.setattr(recent_projects.shutil, "which", lambda name: "C:\\wt.exe")
        argv, kwargs = recent_projects.build_resume_command("C:\\p\\a;b")
        assert argv[0] == "powershell.exe"
        assert kwargs["cwd"] == "C:\\p\\a;b"

    def test_missing_directory_is_not_launched(self, tmp_path, monkeypatch):
        import recent_projects

        popen = []
        monkeypatch.setattr(recent_projects.subprocess, "Popen", lambda *a, **k: popen.append(a))
        assert recent_projects.resume_project(str(tmp_path / "gone")) is False
        assert popen == []

    def test_popen_failure_returns_false(self, tmp_path, monkeypatch):
        import recent_projects

        def boom(*args, **kwargs):
            raise OSError("no terminal")

        monkeypatch.setattr(recent_projects.subprocess, "Popen", boom)
        assert recent_projects.resume_project(str(tmp_path)) is False

class TestAICreditsListenerThreadHop:
    """Same worker-thread problem as the Claude quota / OpenRouter listeners:
    aicredits_credits callbacks arrive on a background thread."""

    def run_in_thread(self, fn):
        import threading

        thread = threading.Thread(target=fn)
        thread.start()
        thread.join()
        QApplication.processEvents()

    def test_aicredits_listener_updates_on_gui_thread(self, make_window, monkeypatch):
        import threading

        import aicredits_credits

        window = make_window()
        seen = []

        def fake_get_credits(force=False):
            seen.append(threading.current_thread())
            return {"status": "uninitialized", "balance_inr": None, "formatted": "..."}

        monkeypatch.setattr(aicredits_credits, "get_credits", fake_get_credits)

        self.run_in_thread(lambda: window._on_aicredits_updated({}))

        assert seen == [threading.main_thread()]


class TestAICreditsBadge:
    """The ₹ badge mirrors the OpenRouter one; spend and request counts only
    appear when a management key (akm-...) with usage:read is configured."""

    def data(self, **overrides):
        payload = {
            "status": "ok",
            "balance_inr": 496.06,
            "formatted": "₹496.06",
            "tier": "normal",
            "spend_inr": 3.94,
            "spend_today_inr": 3.94,
            "requests": 15,
            "requests_today": 15,
            "tokens": 509374,
            "error": None,
        }
        payload.update(overrides)
        return payload

    def test_shows_balance_spend_and_requests(self, make_window, monkeypatch):
        import aicredits_credits

        window = make_window()
        monkeypatch.setattr(aicredits_credits, "get_credits", lambda force=False: self.data())
        window._update_aicredits_badge()

        button = window.aicredits_button
        assert button.text() == "₹496.06"
        assert button.property("tier") == "normal"
        tip = button.toolTip()
        assert "₹496.06" in tip
        assert "₹3.94" in tip
        assert "15" in tip
        assert "509,374" in tip

    def test_partial_shows_management_key_hint(self, make_window, monkeypatch):
        import aicredits_credits

        window = make_window()
        monkeypatch.setattr(
            aicredits_credits,
            "get_credits",
            lambda force=False: self.data(
                status="partial",
                spend_inr=None,
                spend_today_inr=None,
                requests=None,
                requests_today=None,
                tokens=None,
            ),
        )
        window._update_aicredits_badge()

        assert window.aicredits_button.text() == "₹496.06"
        assert "management key" in window.aicredits_button.toolTip()

    def test_missing_key_hides_badge_to_keep_header_narrow(self, make_window, monkeypatch):
        import aicredits_credits

        window = make_window()
        monkeypatch.setattr(
            aicredits_credits, "get_credits", lambda force=False: {"status": "no_key"}
        )
        window._update_aicredits_badge()

        assert not window.aicredits_button.isVisibleTo(window)

    def test_error_state_is_critical(self, make_window, monkeypatch):
        import aicredits_credits

        window = make_window()
        monkeypatch.setattr(
            aicredits_credits,
            "get_credits",
            lambda force=False: {"status": "error", "error": "boom"},
        )
        window._update_aicredits_badge()

        button = window.aicredits_button
        assert button.property("tier") == "critical"
        assert "boom" in button.toolTip()