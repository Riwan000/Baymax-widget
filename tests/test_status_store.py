"""Tests for the widget's status-file reader (status_store.py)."""

import json
import os
import time

import pytest

import status_store


@pytest.fixture
def status_dir(tmp_path, monkeypatch):
    directory = tmp_path / "widget-status"
    directory.mkdir()
    monkeypatch.setattr(status_store, "STATUS_DIR", directory)
    return directory


def write_session(status_dir, session_id, status, age_seconds, **extra):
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


class TestGetSessions:
    def test_permission_sorts_first_then_active_then_finished(self, status_dir):
        write_session(status_dir, "fin", "finished", 5)
        write_session(status_dir, "run", "running", 10)
        write_session(status_dir, "perm", "permission", 300)
        write_session(status_dir, "idle", "idle", 20)

        order = [s.session_id for s in status_store.get_sessions()]
        assert order[0] == "perm"  # permission wins despite being oldest
        assert order[1:3] == ["run", "idle"]  # active, most recent first
        assert order[3] == "fin"

    def test_opencode_sessions_are_merged_in(self, status_dir, monkeypatch):
        import opencode_sessions

        now = time.time()
        monkeypatch.setattr(
            opencode_sessions,
            "query_sessions",
            lambda *args, **kwargs: [{
                "session_id": "ses_live",
                "title": "Fix the widget",
                "directory": "C:/x/widget",
                "project": "widget",
                "model": "deepseek-v4.1-flash",
                "created_at": now - 120,
                "updated_at": now - 3,
                "running": True,
                "tokens_in": 1000,
                "tokens_out": 50,
                "context_tokens": 5000,
                "current_tool": "bash",
                "current_tool_detail": "Running pytest -q",
            }],
        )
        write_session(status_dir, "idle", "idle", 20)

        sessions = status_store.get_sessions()
        by_id = {s.session_id: s for s in sessions}
        live = by_id["ses_live"]
        assert live.tool == "opencode"
        assert live.display_status == "running"
        assert live.task == "Fix the widget"
        assert live.model == "deepseek-v4.1-flash"
        assert live.has_context
        assert live.current_tool_detail == "Running pytest -q"
        # A running OpenCode row sorts ahead of hook rows.
        assert sessions[0].session_id == "ses_live"

    def test_opencode_failure_leaves_hook_sessions_intact(self, status_dir, monkeypatch):
        import opencode_sessions

        def boom(*args, **kwargs):
            raise RuntimeError("database moved")

        monkeypatch.setattr(opencode_sessions, "query_sessions", boom)
        write_session(status_dir, "idle", "idle", 20)

        assert [s.session_id for s in status_store.get_sessions()] == ["idle"]

    def test_running_goes_stale_after_threshold(self, status_dir):
        write_session(status_dir, "old", "running", status_store.STALE_AFTER_SECONDS + 60)
        write_session(status_dir, "fresh", "running", 5)

        by_id = {s.session_id: s for s in status_store.get_sessions()}
        assert by_id["old"].display_status == "stale"
        assert by_id["fresh"].display_status == "running"

    def test_ancient_files_are_pruned(self, status_dir):
        write_session(status_dir, "ancient", "finished", status_store.PRUNE_AFTER_SECONDS + 60)
        assert status_store.get_sessions() == []
        assert not (status_dir / "ancient.json").exists()

    def test_inactive_sessions_over_15_minutes_are_pruned(self, status_dir):
        write_session(status_dir, "inactive", "idle", status_store.INACTIVE_TIMEOUT_SECONDS + 5)
        assert status_store.get_sessions() == []
        assert not (status_dir / "inactive.json").exists()

    def test_underscore_and_corrupt_files_are_skipped(self, status_dir):
        (status_dir / "_window.json").write_text('{"x": 1}', encoding="utf-8")
        (status_dir / "corrupt.json").write_text("{not json", encoding="utf-8")
        write_session(status_dir, "ok", "running", 5)

        sessions = status_store.get_sessions()
        assert [s.session_id for s in sessions] == ["ok"]

    def test_tokens_and_shell_pid_are_loaded(self, status_dir):
        write_session(
            status_dir, "t", "finished", 5,
            tokens={"input": 10, "output": 200}, shellPid=1234,
        )
        session = status_store.get_sessions()[0]
        assert session.tokens_in == 10
        assert session.tokens_out == 200
        assert session.shell_pid == 1234
        assert session.has_tokens

    def test_missing_tokens_default_to_zero(self, status_dir):
        write_session(status_dir, "t", "running", 5)
        session = status_store.get_sessions()[0]
        assert not session.has_tokens
        assert session.shell_pid == 0

    def test_context_tokens_are_loaded(self, status_dir):
        write_session(status_dir, "t", "finished", 5, contextTokens=82_000)
        session = status_store.get_sessions()[0]
        assert session.context_tokens == 82_000
        assert session.has_context

    def test_hook_context_window_mirrors_context_tokens(self, status_dir):
        # The Claude/Antigravity hook's contextTokens is already the latest
        # turn's size, so both fields carry it - there's no separate total to
        # report and the row shows a single pill.
        write_session(status_dir, "t", "finished", 5, contextTokens=82_000)
        session = status_store.get_sessions()[0]
        assert session.context_window == 82_000
        assert session.has_window

    def test_missing_context_tokens_default_to_zero(self, status_dir):
        write_session(status_dir, "t", "running", 5)
        session = status_store.get_sessions()[0]
        assert session.context_tokens == 0
        assert not session.has_context

    def test_current_tool_detail_is_loaded(self, status_dir):
        write_session(
            status_dir, "t", "running", 5,
            currentTool="Edit", currentToolDetail="Editing app.py",
        )
        session = status_store.get_sessions()[0]
        assert session.current_tool == "Edit"
        assert session.current_tool_detail == "Editing app.py"

    def test_missing_current_tool_defaults_to_empty(self, status_dir):
        write_session(status_dir, "t", "running", 5)
        session = status_store.get_sessions()[0]
        assert session.current_tool == ""
        assert session.current_tool_detail == ""

    def test_language_icon_is_loaded(self, status_dir):
        write_session(status_dir, "t", "running", 5, languageIcon="🐍")
        session = status_store.get_sessions()[0]
        assert session.language_icon == "🐍"

    def test_missing_language_icon_defaults_to_empty(self, status_dir):
        write_session(status_dir, "t", "running", 5)
        session = status_store.get_sessions()[0]
        assert session.language_icon == ""

    def test_model_is_loaded(self, status_dir):
        write_session(status_dir, "t", "running", 5, model="claude-sonnet-5-20250929")
        session = status_store.get_sessions()[0]
        assert session.model == "claude-sonnet-5-20250929"
        assert session.has_model

    def test_missing_model_defaults_to_empty(self, status_dir):
        write_session(status_dir, "t", "running", 5)
        session = status_store.get_sessions()[0]
        assert session.model == ""
        assert not session.has_model

    def test_tool_is_loaded(self, status_dir):
        write_session(status_dir, "t", "running", 5, tool="antigravity")
        session = status_store.get_sessions()[0]
        assert session.tool == "antigravity"

    def test_missing_tool_defaults_to_claude(self, status_dir):
        write_session(status_dir, "t", "running", 5)
        session = status_store.get_sessions()[0]
        assert session.tool == "claude"


class TestClearFinished:
    def test_removes_only_finished(self, status_dir):
        write_session(status_dir, "fin", "finished", 5)
        write_session(status_dir, "run", "running", 5)

        status_store.clear_finished()
        remaining = [s.session_id for s in status_store.get_sessions()]
        assert remaining == ["run"]


class TestFormatting:
    def test_format_tokens(self):
        assert status_store.format_tokens(0) == "0"
        assert status_store.format_tokens(999) == "999"
        assert status_store.format_tokens(1500) == "1.5k"
        assert status_store.format_tokens(30250) == "30k"
        assert status_store.format_tokens(2_400_000) == "2.4M"

    def test_format_relative(self):
        assert status_store.format_relative(2) == "just now"
        assert status_store.format_relative(45) == "45s ago"
        assert status_store.format_relative(120) == "2m ago"
        assert status_store.format_relative(7200) == "2h ago"
        assert status_store.format_relative(180000) == "2d ago"

    def test_format_tokens_precise(self):
        assert status_store.format_tokens_precise(151_300) == "151.3k"
        assert status_store.format_tokens_precise(200_000) == "200.0k"


class TestShortModelLabel:
    def test_current_id_style(self):
        assert status_store.short_model_label("claude-sonnet-5-20250929") == "Sonnet 5"
        assert status_store.short_model_label("claude-opus-4-8") == "Opus 4.8"
        assert status_store.short_model_label("claude-haiku-4-5-20251001") == "Haiku 4.5"
        assert status_store.short_model_label("claude-fable-5") == "Fable 5"

    def test_older_version_before_family_style(self):
        assert status_store.short_model_label("claude-3-5-sonnet-20241022") == "Sonnet 3.5"

    def test_gemini_models(self):
        assert status_store.short_model_label("gemini-3.7-flash") == "Gemini 3.7 Flash"
        assert status_store.short_model_label("Gemini 3.7 Flash (High)") == "Gemini 3.7 Flash"
        assert status_store.short_model_label("gemini-2.5-pro") == "Gemini 2.5 Pro"
        assert status_store.short_model_label("auto") == "Auto"

    def test_unrecognized_id_falls_back_to_raw(self):
        assert status_store.short_model_label("some-future-model") == "some-future-model"

    def test_empty_returns_empty(self):
        assert status_store.short_model_label("") == ""
        assert status_store.short_model_label(None) == ""


class TestTokenTier:
    def test_below_warn_threshold_is_default_grey(self):
        assert status_store.token_tier(0) == ""
        assert status_store.token_tier(99_999) == ""

    def test_warn_tier_at_100k(self):
        assert status_store.token_tier(100_000) == "warn"
        assert status_store.token_tier(149_999) == "warn"

    def test_high_tier_at_150k(self):
        assert status_store.token_tier(150_000) == "high"
        assert status_store.token_tier(199_999) == "high"

    def test_critical_tier_at_200k(self):
        assert status_store.token_tier(200_000) == "critical"
        assert status_store.token_tier(500_000) == "critical"


class TestTurnTracking:
    def test_loads_turn_duration_started_at_and_prompt(self, status_dir):
        write_session(
            status_dir,
            "turn_sess",
            "finished",
            age_seconds=1,
            turnDuration=14.5,
            turnStartedAt=1700000000.0,
            prompt="Refactor auth",
        )
        sessions = status_store.get_sessions()
        assert len(sessions) == 1
        s = sessions[0]
        assert s.turn_duration == 14.5
        assert s.turn_started_at == 1700000000.0
        assert s.prompt == "Refactor auth"

    def test_falls_back_when_turn_duration_absent(self, status_dir):
        write_session(status_dir, "legacy_sess", "finished", age_seconds=1)
        sessions = status_store.get_sessions()
        assert len(sessions) == 1
        s = sessions[0]
        assert s.turn_duration == 0.0
        assert s.turn_started_at == 0.0
        assert s.prompt == "some task"


class TestSimplifyDescription:
    def test_task_notification_with_summary(self):
        raw = '<task-notification>\n<task-id>xyz</task-id>\n<summary>Agent "5C: migrate plan_tier flag" finished</summary>\n</task-notification>'
        assert status_store.simplify_task(raw) == 'Agent "5C: migrate plan_tier flag" finished'

    def test_task_notification_fallback(self):
        raw = '<task-notification>\n<task-id>xyz</task-id>\n<status>completed</status>\n</task-notification>'
        assert status_store.simplify_task(raw) == 'Background task completed'

    def test_agent_message_subagent_handback(self):
        raw = (
            '<agent-message from="abc">\n'
            '[Subagent hand-back] The text below is the final report... The report follows:\n'
            '  ## Verdict: REFUTED\n'
            '  The fixes from my last report hold.\n'
            '</agent-message>'
        )
        assert status_store.simplify_task(raw) == 'Subagent: Verdict: REFUTED — The fixes from my last report hold.'

    def test_human_prompt_preserved(self):
        assert status_store.simplify_task("how about we divide it into features") == "how about we divide it into features"

    def test_simplify_tool_detail_task_waiting(self):
        raw = 'Running F="C:/tasks/bb4.output"; for i in $(seq 1 55); do grep -qE "..."'
        assert status_store.simplify_tool_detail("Bash", raw) == "Waiting for background task"

    def test_simplify_tool_detail_python_script(self):
        raw = 'Running python - <<\'PYEOF\' p="test_variant.py" s=open(p).read()'
        assert status_store.simplify_tool_detail("Bash", raw) == "Running python script (test_variant.py)"


class TestFileCache:
    def _write(self, path, request_id, mtime_ns):
        path.write_text(json.dumps({
            "sessionId": "s", "status": "permission",
            "updatedAt": time.time(), "permRequestId": request_id,
        }), encoding="utf-8")
        os.utime(path, ns=(mtime_ns, mtime_ns))

    def test_replaced_request_is_seen_despite_equal_timestamp_and_size(self, tmp_path):
        path = tmp_path / "s.json"
        now = time.time_ns()
        self._write(path, "9" * 16, now)
        assert status_store._load_one(path).perm_request_id == "9" * 16
        self._write(path, "a" * 16, now)
        assert status_store._load_one(path).perm_request_id == "a" * 16

    def test_settled_file_is_read_only_once(self, tmp_path, monkeypatch):
        path = tmp_path / "s.json"
        self._write(path, "9" * 16, time.time_ns() - 60_000_000_000)
        reads = []
        real_loads = json.loads
        monkeypatch.setattr(status_store.json, "loads", lambda text: reads.append(1) or real_loads(text))
        status_store._load_one(path)
        status_store._load_one(path)
        assert len(reads) == 1
