"""Tests for the Claude Code hook script (hooks/widget_status.py)."""

import io
import json
import os
import threading
import time

import pytest

import antigravity_status as ags
import widget_status as ws


@pytest.fixture
def status_dir(tmp_path, monkeypatch):
    directory = tmp_path / "widget-status"
    monkeypatch.setattr(ws, "STATUS_DIR", directory)
    return directory


def write_transcript(path, entries):
    lines = [json.dumps(entry) for entry in entries]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    return path


def assistant_entry(message_id, input_tokens, output_tokens, uuid=None, model=None):
    message = {
        "id": message_id,
        "usage": {"input_tokens": input_tokens, "output_tokens": output_tokens},
    }
    if model is not None:
        message["model"] = model
    return {
        "type": "assistant",
        "uuid": uuid or f"uuid-{message_id}-{input_tokens}-{output_tokens}",
        "message": message,
    }


class TestSumTurnTokens:
    def test_dedupes_lines_sharing_one_message_id(self, tmp_path):
        # One API message split across two JSONL lines (thinking + tool_use)
        # repeats the same usage object - it must be counted once.
        transcript = write_transcript(
            tmp_path / "t.jsonl",
            [
                assistant_entry("msg_1", 5, 400, uuid="a"),
                assistant_entry("msg_1", 5, 400, uuid="b"),
            ],
        )
        assert ws.sum_turn_tokens(transcript, 0) == {"input": 5, "output": 400}

    def test_sums_distinct_messages(self, tmp_path):
        transcript = write_transcript(
            tmp_path / "t.jsonl",
            [
                assistant_entry("msg_1", 5, 100),
                assistant_entry("msg_2", 3, 50),
            ],
        )
        assert ws.sum_turn_tokens(transcript, 0) == {"input": 8, "output": 150}

    def test_entries_without_message_id_count_individually(self, tmp_path):
        entries = [
            {
                "uuid": "u1",
                "message": {"usage": {"input_tokens": 1, "output_tokens": 10}},
            },
            {
                "uuid": "u2",
                "message": {"usage": {"input_tokens": 2, "output_tokens": 20}},
            },
        ]
        transcript = write_transcript(tmp_path / "t.jsonl", entries)
        assert ws.sum_turn_tokens(transcript, 0) == {"input": 3, "output": 30}

    def test_offset_skips_earlier_turns(self, tmp_path):
        old_line = json.dumps(assistant_entry("msg_old", 999, 999))
        transcript = tmp_path / "t.jsonl"
        transcript.write_text(old_line + "\n", encoding="utf-8")
        offset = transcript.stat().st_size
        with open(transcript, "a", encoding="utf-8") as handle:
            handle.write(json.dumps(assistant_entry("msg_new", 4, 40)) + "\n")

        assert ws.sum_turn_tokens(transcript, offset) == {"input": 4, "output": 40}

    def test_none_offset_returns_none(self, tmp_path):
        # A resumed session has no recorded offset; summing from 0 would
        # report the entire transcript as one turn.
        transcript = write_transcript(
            tmp_path / "t.jsonl", [assistant_entry("msg_1", 5, 100)]
        )
        assert ws.sum_turn_tokens(transcript, None) is None

    def test_missing_transcript_returns_none(self, tmp_path):
        assert ws.sum_turn_tokens(tmp_path / "missing.jsonl", 0) is None
        assert ws.sum_turn_tokens(None, 0) is None

    def test_lines_without_usage_are_ignored(self, tmp_path):
        entries = [
            {"type": "user", "uuid": "u1", "message": {"role": "user"}},
            {"type": "permission-mode", "permissionMode": "auto"},
        ]
        transcript = write_transcript(tmp_path / "t.jsonl", entries)
        assert ws.sum_turn_tokens(transcript, 0) is None


class TestLatestContextSize:
    def test_returns_latest_usage_total(self, tmp_path):
        transcript = write_transcript(
            tmp_path / "t.jsonl",
            [
                {
                    "message": {
                        "usage": {
                            "input_tokens": 10,
                            "cache_creation_input_tokens": 20,
                            "cache_read_input_tokens": 30,
                        }
                    }
                },
                {
                    "message": {
                        "usage": {
                            "input_tokens": 1,
                            "cache_creation_input_tokens": 2,
                            "cache_read_input_tokens": 97,
                        }
                    }
                },
            ],
        )
        assert ws.latest_context_size(transcript) == 100

    def test_missing_cache_fields_default_to_zero(self, tmp_path):
        transcript = write_transcript(
            tmp_path / "t.jsonl", [{"message": {"usage": {"input_tokens": 5}}}]
        )
        assert ws.latest_context_size(transcript) == 5

    def test_lines_without_usage_are_skipped(self, tmp_path):
        transcript = write_transcript(
            tmp_path / "t.jsonl",
            [
                {"message": {"usage": {"input_tokens": 42}}},
                {"type": "user", "message": {"role": "user"}},
            ],
        )
        assert ws.latest_context_size(transcript) == 42

    def test_missing_transcript_returns_none(self, tmp_path):
        assert ws.latest_context_size(tmp_path / "missing.jsonl") is None
        assert ws.latest_context_size(None) is None

    def test_no_usage_entries_returns_none(self, tmp_path):
        transcript = write_transcript(
            tmp_path / "t.jsonl", [{"type": "permission-mode", "permissionMode": "auto"}]
        )
        assert ws.latest_context_size(transcript) is None

    def test_only_reads_tail_of_large_transcript(self, tmp_path, monkeypatch):
        monkeypatch.setattr(ws, "CONTEXT_TAIL_BYTES", 200)
        old_line = json.dumps({"message": {"usage": {"input_tokens": 999_999}}})
        padding = " " * 500  # forces the real usage entry past the tail window
        transcript = tmp_path / "t.jsonl"
        transcript.write_text(f"{old_line}\n// {padding}\n", encoding="utf-8")
        with open(transcript, "a", encoding="utf-8") as handle:
            handle.write(json.dumps({"message": {"usage": {"input_tokens": 7}}}) + "\n")

        assert ws.latest_context_size(transcript) == 7


class TestLatestModel:
    def test_returns_model_from_latest_entry(self, tmp_path):
        transcript = write_transcript(
            tmp_path / "t.jsonl",
            [
                assistant_entry("msg_1", 5, 100, model="claude-haiku-4-5-20251001"),
                assistant_entry("msg_2", 3, 50, model="claude-sonnet-5-20250929"),
            ],
        )
        assert ws.latest_model(transcript) == "claude-sonnet-5-20250929"

    def test_skips_entries_without_model(self, tmp_path):
        transcript = write_transcript(
            tmp_path / "t.jsonl",
            [
                assistant_entry("msg_1", 5, 100, model="claude-sonnet-5-20250929"),
                assistant_entry("msg_2", 3, 50),
            ],
        )
        assert ws.latest_model(transcript) == "claude-sonnet-5-20250929"

    def test_no_model_anywhere_returns_none(self, tmp_path):
        transcript = write_transcript(tmp_path / "t.jsonl", [assistant_entry("msg_1", 5, 100)])
        assert ws.latest_model(transcript) is None

    def test_missing_transcript_returns_none(self, tmp_path):
        assert ws.latest_model(tmp_path / "missing.jsonl") is None
        assert ws.latest_model(None) is None


class TestFindStableAncestorPid:
    def test_walks_up_to_claude_exe(self, monkeypatch):
        processes = {
            100: (50, "cmd.exe"),      # ephemeral hook wrapper
            50: (10, "claude.exe"),    # the CLI itself
            10: (1, "powershell.exe"),
        }
        monkeypatch.setattr(ws, "_snapshot_processes", lambda: processes)
        assert ws.find_stable_ancestor_pid(100) == 50

    def test_start_pid_already_claude(self, monkeypatch):
        processes = {50: (10, "claude.exe"), 10: (1, "powershell.exe")}
        monkeypatch.setattr(ws, "_snapshot_processes", lambda: processes)
        assert ws.find_stable_ancestor_pid(50) == 50

    def test_no_claude_in_chain_falls_back_to_start(self, monkeypatch):
        processes = {100: (10, "cmd.exe"), 10: (1, "powershell.exe")}
        monkeypatch.setattr(ws, "_snapshot_processes", lambda: processes)
        assert ws.find_stable_ancestor_pid(100) == 100

    def test_unknown_pid_falls_back_to_start(self, monkeypatch):
        monkeypatch.setattr(ws, "_snapshot_processes", lambda: {})
        assert ws.find_stable_ancestor_pid(123) == 123

    def test_parent_cycle_terminates(self, monkeypatch):
        processes = {100: (200, "a.exe"), 200: (100, "b.exe")}
        monkeypatch.setattr(ws, "_snapshot_processes", lambda: processes)
        assert ws.find_stable_ancestor_pid(100) == 100


class TestHandlers:
    @pytest.fixture(autouse=True)
    def no_real_widget_spawn(self, monkeypatch):
        """handle_session_start now launches the widget process - these
        tests must not actually spawn it. test_session_start_spawns_widget
        overrides this patch to assert on calls instead."""
        monkeypatch.setattr(ws, "spawn_widget", lambda: None)

    def read_record(self, status_dir, session_id):
        return json.loads((status_dir / f"{session_id}.json").read_text(encoding="utf-8"))

    def test_lifecycle_idle_running_finished_removed(self, status_dir, tmp_path):
        transcript = write_transcript(
            tmp_path / "t.jsonl", [assistant_entry("msg_0", 1, 1)]
        )
        ws.handle_session_start("s1", "C:/x/proj", {}, 42)
        record = self.read_record(status_dir, "s1")
        assert record["status"] == "idle"
        assert record["project"] == "proj"
        assert record["shellPid"] == 42

        ws.handle_prompt_submit(
            "s1", "C:/x/proj", {"prompt": "do it", "transcript_path": str(transcript)}, 42
        )
        record = self.read_record(status_dir, "s1")
        assert record["status"] == "running"
        assert record["task"] == "do it"
        assert record["transcriptOffset"] == transcript.stat().st_size

        with open(transcript, "a", encoding="utf-8") as handle:
            handle.write(
                json.dumps(assistant_entry("msg_1", 7, 70, model="claude-sonnet-5-20250929"))
                + "\n"
            )

        ws.handle_stop("s1", "C:/x/proj", {"transcript_path": str(transcript)}, 42)
        record = self.read_record(status_dir, "s1")
        assert record["status"] == "finished"
        assert record["tokens"] == {"input": 7, "output": 70}
        assert record["contextTokens"] == 7
        assert record["model"] == "claude-sonnet-5-20250929"

        ws.handle_session_end("s1", "C:/x/proj", {}, 42)
        assert not (status_dir / "s1.json").exists()

    def test_session_start_spawns_widget(self, status_dir, monkeypatch):
        calls = []
        monkeypatch.setattr(ws, "spawn_widget", lambda: calls.append(True))

        ws.handle_session_start("s1", "C:/x/proj", {}, 42)

        assert calls == [True]

    def test_stop_without_offset_skips_tokens(self, status_dir, tmp_path):
        # Resumed session: Stop fires but prompt-submit never recorded an
        # offset - the whole transcript must NOT be summed as one turn.
        transcript = write_transcript(
            tmp_path / "t.jsonl", [assistant_entry("msg_1", 999, 999)]
        )
        ws.handle_session_start("s2", "C:/x/proj", {}, 42)
        ws.handle_stop("s2", "C:/x/proj", {"transcript_path": str(transcript)}, 42)
        record = self.read_record(status_dir, "s2")
        assert record["status"] == "finished"
        assert "tokens" not in record

    def test_stop_without_transcript_skips_context_tokens(self, status_dir):
        ws.handle_session_start("s2b", "C:/x/proj", {}, 42)
        ws.handle_stop("s2b", "C:/x/proj", {}, 42)
        record = self.read_record(status_dir, "s2b")
        assert record["status"] == "finished"
        assert "contextTokens" not in record
        assert "model" not in record

    def test_stop_records_model_from_transcript(self, status_dir, tmp_path):
        transcript = write_transcript(
            tmp_path / "t.jsonl",
            [assistant_entry("msg_1", 5, 40, model="claude-opus-4-8")],
        )
        ws.handle_session_start("s2c", "C:/x/proj", {}, 42)
        ws.handle_stop("s2c", "C:/x/proj", {"transcript_path": str(transcript)}, 42)
        assert self.read_record(status_dir, "s2c")["model"] == "claude-opus-4-8"

    def test_stop_keeps_previous_model_when_turn_has_none(self, status_dir, tmp_path):
        # e.g. a turn with no assistant usage entry yet - shouldn't blank out
        # a model recorded on an earlier turn.
        transcript = write_transcript(tmp_path / "t.jsonl", [])
        ws.handle_session_start("s2d", "C:/x/proj", {}, 42)
        path = ws.status_path("s2d")
        record = json.loads(path.read_text(encoding="utf-8"))
        record["model"] = "claude-sonnet-5-20250929"
        ws.atomic_write(path, record)

        ws.handle_stop("s2d", "C:/x/proj", {"transcript_path": str(transcript)}, 42)
        assert self.read_record(status_dir, "s2d")["model"] == "claude-sonnet-5-20250929"

    def test_tool_complete_only_clears_permission(self, status_dir):
        ws.handle_session_start("s3", "C:/x/proj", {}, 42)
        ws.handle_stop("s3", "C:/x/proj", {}, 42)

        # Async race: a late PostToolUse landing after Stop must not flip
        # a finished session back to running.
        ws.handle_tool_complete("s3", "C:/x/proj", {}, 42)
        assert self.read_record(status_dir, "s3")["status"] == "finished"

        ws.handle_notification(
            "s3", "C:/x/proj", {"message": "Claude needs your permission to use Bash"}, 42
        )
        assert self.read_record(status_dir, "s3")["status"] == "permission"

        ws.handle_tool_complete("s3", "C:/x/proj", {}, 42)
        record = self.read_record(status_dir, "s3")
        assert record["status"] == "running"
        assert record["alert"] == ""

    def test_tool_complete_without_record_is_noop(self, status_dir):
        ws.handle_tool_complete("ghost", "C:/x/proj", {}, 42)
        assert not (status_dir / "ghost.json").exists()

    def test_notification_ignores_non_permission_messages(self, status_dir):
        ws.handle_session_start("s4", "C:/x/proj", {}, 42)
        ws.handle_notification("s4", "C:/x/proj", {"message": "Claude is waiting for input"}, 42)
        assert self.read_record(status_dir, "s4")["status"] == "idle"

    def test_tool_start_records_read_of_named_file(self, status_dir):
        ws.handle_session_start("s5", "C:/x/proj", {}, 42)
        ws.handle_tool_start(
            "s5", "C:/x/proj",
            {"tool_name": "Read", "tool_input": {"file_path": "C:/x/proj/README.md"}},
            42,
        )
        record = self.read_record(status_dir, "s5")
        assert record["currentTool"] == "Read"
        assert record["currentToolDetail"] == "Reading README.md"
        assert record["status"] == "running"

    def test_tool_start_records_edit_of_named_file(self, status_dir):
        ws.handle_session_start("s6", "C:/x/proj", {}, 42)
        ws.handle_tool_start(
            "s6", "C:/x/proj",
            {"tool_name": "Edit", "tool_input": {"file_path": "C:/x/proj/app.py"}},
            42,
        )
        assert self.read_record(status_dir, "s6")["currentToolDetail"] == "Editing app.py"

    def test_tool_start_records_bash_command(self, status_dir):
        ws.handle_session_start("s7", "C:/x/proj", {}, 42)
        ws.handle_tool_start(
            "s7", "C:/x/proj",
            {"tool_name": "Bash", "tool_input": {"command": "pytest tests/"}},
            42,
        )
        assert self.read_record(status_dir, "s7")["currentToolDetail"] == "Running pytest tests/"

    def test_tool_start_unknown_tool_uses_generic_fallback(self, status_dir):
        ws.handle_session_start("s8", "C:/x/proj", {}, 42)
        ws.handle_tool_start(
            "s8", "C:/x/proj", {"tool_name": "SomeFutureTool", "tool_input": {}}, 42
        )
        assert self.read_record(status_dir, "s8")["currentToolDetail"] == "Using SomeFutureTool"

    def test_stop_clears_current_tool(self, status_dir):
        ws.handle_session_start("s9", "C:/x/proj", {}, 42)
        ws.handle_tool_start(
            "s9", "C:/x/proj", {"tool_name": "Read", "tool_input": {"file_path": "a.py"}}, 42
        )
        ws.handle_stop("s9", "C:/x/proj", {}, 42)
        record = self.read_record(status_dir, "s9")
        assert record["currentTool"] == ""
        assert record["currentToolDetail"] == ""

    def test_prompt_submit_clears_stale_tool_from_previous_turn(self, status_dir):
        ws.handle_session_start("s10", "C:/x/proj", {}, 42)
        ws.handle_tool_start(
            "s10", "C:/x/proj", {"tool_name": "Bash", "tool_input": {"command": "pytest"}}, 42
        )
        ws.handle_prompt_submit("s10", "C:/x/proj", {"prompt": "next task"}, 42)
        assert self.read_record(status_dir, "s10")["currentToolDetail"] == ""

    def test_session_start_records_language_icon(self, status_dir, tmp_path):
        project = tmp_path / "proj"
        project.mkdir()
        (project / "pyproject.toml").write_text("", encoding="utf-8")

        ws.handle_session_start("s11", str(project), {}, 42)

        assert self.read_record(status_dir, "s11")["languageIcon"] == "🐍"

    def test_session_start_keeps_cached_language_icon_on_resume(self, status_dir, tmp_path):
        project = tmp_path / "proj"
        project.mkdir()
        (project / "pyproject.toml").write_text("", encoding="utf-8")

        ws.handle_session_start("s12", str(project), {}, 42)
        (project / "package.json").write_text("", encoding="utf-8")
        ws.handle_session_start("s12", str(project), {}, 42)

        # Cached at first SessionStart - a later marker file appearing (or a
        # second SessionStart on a resumed session) must not flip it.
        assert self.read_record(status_dir, "s12")["languageIcon"] == "🐍"

    def test_session_start_unknown_project_has_no_language_icon(self, status_dir, tmp_path):
        project = tmp_path / "proj"
        project.mkdir()

        ws.handle_session_start("s13", str(project), {}, 42)

        assert self.read_record(status_dir, "s13")["languageIcon"] == ""


class TestDescribeToolUse:
    def test_read_without_file_path_uses_generic_phrase(self):
        assert ws.describe_tool_use("Read", {}) == "Reading a file"

    def test_bash_without_command_uses_generic_phrase(self):
        assert ws.describe_tool_use("Bash", {}) == "Running a command"

    def test_bash_cd_shortens_to_folder_name(self):
        command = 'cd "C:/Users/dev/Desktop/Claude_space/widget"'
        assert ws.describe_tool_use("Bash", {"command": command}) == "cd widget/"

    def test_bash_cd_unquoted_shortens_to_folder_name(self):
        assert ws.describe_tool_use("Bash", {"command": "cd widget"}) == "cd widget/"

    def test_bash_cd_chained_keeps_remaining_command(self):
        command = 'cd "C:/Users/dev/Desktop/widget" && pytest tests/'
        assert ws.describe_tool_use("Bash", {"command": command}) == "cd widget/ && pytest tests/"

    def test_grep_includes_pattern(self):
        assert ws.describe_tool_use("Grep", {"pattern": "TODO"}) == "Searching for TODO"

    def test_non_dict_tool_input_does_not_raise(self):
        assert ws.describe_tool_use("Read", None) == "Reading a file"

    def test_empty_tool_name_uses_generic_working_label(self):
        assert ws.describe_tool_use("", {}) == "Working"


class TestDetectLanguageIcon:
    def test_pyproject_toml_is_python(self, tmp_path):
        (tmp_path / "pyproject.toml").write_text("", encoding="utf-8")
        assert ws.detect_language_icon(tmp_path) == "🐍"

    def test_requirements_txt_is_python(self, tmp_path):
        (tmp_path / "requirements.txt").write_text("", encoding="utf-8")
        assert ws.detect_language_icon(tmp_path) == "🐍"

    def test_loose_py_file_is_python(self, tmp_path):
        (tmp_path / "app.py").write_text("", encoding="utf-8")
        assert ws.detect_language_icon(tmp_path) == "🐍"

    def test_package_json_is_node(self, tmp_path):
        (tmp_path / "package.json").write_text("", encoding="utf-8")
        assert ws.detect_language_icon(tmp_path) == "📦"

    def test_cargo_toml_is_rust(self, tmp_path):
        (tmp_path / "Cargo.toml").write_text("", encoding="utf-8")
        assert ws.detect_language_icon(tmp_path) == "🦀"

    def test_go_mod_is_go(self, tmp_path):
        (tmp_path / "go.mod").write_text("", encoding="utf-8")
        assert ws.detect_language_icon(tmp_path) == "🐹"

    def test_no_markers_returns_empty(self, tmp_path):
        (tmp_path / "notes.txt").write_text("", encoding="utf-8")
        assert ws.detect_language_icon(tmp_path) == ""

    def test_missing_directory_returns_empty(self, tmp_path):
        assert ws.detect_language_icon(tmp_path / "does-not-exist") == ""


class TestSpawnWidget:
    @pytest.fixture(autouse=True)
    def allow_spawn(self, monkeypatch):
        """conftest turns launching off for the whole run; Popen is faked here."""
        monkeypatch.delenv("WIDGET_NO_SPAWN", raising=False)

    @pytest.mark.parametrize("module", [ws, ags], ids=["claude", "antigravity"])
    @pytest.mark.parametrize("value, launches", [("1", 0), ("", 1)])
    def test_no_spawn_env_blocks_launch(self, tmp_path, monkeypatch, module, value, launches):
        for name in ("WIDGET_PYTHONW", "WIDGET_APP"):
            target = tmp_path / name
            target.write_text("", encoding="utf-8")
            monkeypatch.setattr(module, name, target)
        calls = []
        monkeypatch.setattr(module.subprocess, "Popen", lambda *a, **k: calls.append(a))
        monkeypatch.setenv("WIDGET_NO_SPAWN", value)

        module.spawn_widget()

        assert len(calls) == launches

    def test_launches_pythonw_with_app_path(self, tmp_path, monkeypatch):
        pythonw = tmp_path / "pythonw.exe"
        pythonw.write_text("", encoding="utf-8")
        app_script = tmp_path / "app.py"
        app_script.write_text("", encoding="utf-8")
        monkeypatch.setattr(ws, "WIDGET_PYTHONW", pythonw)
        monkeypatch.setattr(ws, "WIDGET_APP", app_script)

        calls = []
        monkeypatch.setattr(
            ws.subprocess, "Popen", lambda args, **kwargs: calls.append((args, kwargs))
        )

        ws.spawn_widget()

        assert len(calls) == 1
        args, kwargs = calls[0]
        assert args == [str(pythonw), str(app_script)]
        assert kwargs["creationflags"] & ws.subprocess.DETACHED_PROCESS

    def test_missing_pythonw_is_noop(self, tmp_path, monkeypatch):
        monkeypatch.setattr(ws, "WIDGET_PYTHONW", tmp_path / "missing-pythonw.exe")
        monkeypatch.setattr(ws, "WIDGET_APP", tmp_path / "app.py")

        calls = []
        monkeypatch.setattr(
            ws.subprocess, "Popen", lambda *a, **k: calls.append((a, k))
        )

        ws.spawn_widget()

        assert calls == []

    def test_missing_app_script_is_noop(self, tmp_path, monkeypatch):
        pythonw = tmp_path / "pythonw.exe"
        pythonw.write_text("", encoding="utf-8")
        monkeypatch.setattr(ws, "WIDGET_PYTHONW", pythonw)
        monkeypatch.setattr(ws, "WIDGET_APP", tmp_path / "missing-app.py")

        calls = []
        monkeypatch.setattr(
            ws.subprocess, "Popen", lambda *a, **k: calls.append((a, k))
        )

        ws.spawn_widget()

        assert calls == []


class TestHelpers:
    def test_sanitize_session_id(self):
        assert ws.sanitize_session_id("abc-123") == "abc-123"
        assert ws.sanitize_session_id("a/b\\c:d") == "a-b-c-d"
        assert ws.sanitize_session_id("") is None
        assert ws.sanitize_session_id("///") is None

    def test_truncate(self):
        assert ws.truncate("short") == "short"
        long_text = "word " * 100
        result = ws.truncate(long_text)
        assert len(result) <= ws.MAX_TASK_CHARS
        assert result.endswith("…")
        assert ws.truncate("  spaced\n\nout  ") == "spaced out"


class TestParsePermissionChoices:
    """Tests for the option-token parser used by handle_notification."""

    def test_bracket_slash_format(self):
        msg = "Do you want to allow this? [y/n/always/skip]"
        assert ws.parse_permission_choices(msg) == ["y", "n", "always", "skip"]

    def test_bracket_pipe_format(self):
        msg = "Approve? [yes|no|abort]"
        assert ws.parse_permission_choices(msg) == ["yes", "no", "abort"]

    def test_bracket_comma_format(self):
        msg = "Choose [allow, deny]"
        assert ws.parse_permission_choices(msg) == ["allow", "deny"]

    def test_numbered_list_dot(self):
        msg = "Options:\n1. Yes, allow\n2. No, deny\n3. Always allow"
        assert ws.parse_permission_choices(msg) == ["1", "2", "3"]

    def test_numbered_list_paren(self):
        msg = "1) Yes\n2) No"
        assert ws.parse_permission_choices(msg) == ["1", "2"]

    def test_fallback_yn_when_no_pattern(self):
        msg = "This operation needs permission to proceed."
        assert ws.parse_permission_choices(msg) == ["y", "n"]

    def test_bracket_takes_priority_over_numbered(self):
        msg = "1. option\n2. other\nAnswer [y/n]"
        assert ws.parse_permission_choices(msg) == ["y", "n"]

    def test_lowercase_normalisation(self):
        msg = "Choose [Y/N/ALWAYS]"
        assert ws.parse_permission_choices(msg) == ["y", "n", "always"]


class TestHandleNotificationChoices:
    """Tests that handle_notification stores alertFull and alertChoices."""

    def test_stores_alert_full_and_choices(self, status_dir, monkeypatch):
        monkeypatch.setattr(ws, "STATUS_DIR", status_dir)
        monkeypatch.setattr(ws, "find_stable_ancestor_pid", lambda pid: pid)

        msg = "Tool needs permission to run bash. [y/n/always]"
        ws.handle_notification("sess1", "/tmp/proj", {"message": msg}, 999)

        import json
        record = json.loads((status_dir / "sess1.json").read_text())
        assert record["status"] == "permission"
        assert record["alertChoices"] == ["y", "n", "always"]
        assert record["alertFull"] == " ".join(msg.split())
        # Original short alert still present
        assert "alert" in record

    def test_alert_full_capped_at_2000(self, status_dir, monkeypatch):
        monkeypatch.setattr(ws, "STATUS_DIR", status_dir)
        monkeypatch.setattr(ws, "find_stable_ancestor_pid", lambda pid: pid)

        long_msg = "permission " + ("x " * 1500)
        ws.handle_notification("sess2", "/tmp/proj", {"message": long_msg}, 999)

        import json
        record = json.loads((status_dir / "sess2.json").read_text())
        assert len(record["alertFull"]) <= ws.MAX_ALERT_FULL_CHARS

    def test_handle_tool_complete_clears_choices(self, status_dir, monkeypatch):
        monkeypatch.setattr(ws, "STATUS_DIR", status_dir)
        monkeypatch.setattr(ws, "find_stable_ancestor_pid", lambda pid: pid)

        msg = "permission needed [y/n]"
        ws.handle_notification("sess3", "/tmp/proj", {"message": msg}, 999)
        ws.handle_tool_complete(
            "sess3", "/tmp/proj",
            {"tool_name": "bash", "tool_input": {}}, 999,
        )

        import json
        record = json.loads((status_dir / "sess3.json").read_text())
        assert record["status"] == "running"
        assert record["alertFull"] == ""
        assert record["alertChoices"] == []


class TestAtomicWrite:
    def test_a_file_being_read_is_replaced_once_it_is_free(self, status_dir):
        path = status_dir / "p1.json"
        ws.atomic_write(path, {"status": "running"})
        reader = open(path, encoding="utf-8")
        threading.Timer(0.06, reader.close).start()
        ws.atomic_write(path, {"status": "finished"})
        assert json.loads(path.read_text(encoding="utf-8")) == {"status": "finished"}

    def test_one_that_never_gets_free_leaves_nothing_behind(self, status_dir):
        path = status_dir / "p1.json"
        ws.atomic_write(path, {"status": "running"})
        with open(path, encoding="utf-8"):
            started = time.monotonic()
            with pytest.raises(PermissionError):
                ws.atomic_write(path, {"status": "finished"})
            assert time.monotonic() - started < 2
        assert [p.name for p in status_dir.iterdir()] == ["p1.json"]


class TestPermissionRequest:
    """The PermissionRequest hook: remote approve/deny through a response
    file. Every path that isn't an exact, matching answer must return None
    (no decision), which makes Claude Code show its own terminal prompt."""

    BASH = {"tool_name": "Bash", "tool_input": {"command": "rm -rf build", "description": "Clean"}}
    ALLOW_RULE = {
        "type": "addRules",
        "rules": [{"toolName": "Bash", "ruleContent": "rm -rf build"}],
        "behavior": "allow",
        "destination": "localSettings",
    }

    @pytest.fixture(autouse=True)
    def fast_hook(self, status_dir, monkeypatch):
        monkeypatch.setattr(ws, "PERMISSION_POLL_INTERVAL", 0.005)
        monkeypatch.setattr(ws, "PERMISSION_RECHECK_EVERY_POLLS", 2)
        monkeypatch.setattr(ws, "widget_is_running", lambda: True)
        monkeypatch.setattr(ws, "spawn_widget", lambda: None)
        monkeypatch.setenv(ws.PERMISSION_WAIT_ENV, "3")

    def read_record(self, status_dir, session_id="p1"):
        return json.loads((status_dir / f"{session_id}.json").read_text(encoding="utf-8"))

    def answer_when_waiting(self, status_dir, payload_for, session_id="p1", file_id=None, before_answer=None):
        """Plays the widget: waits for the hook's request id to appear in the
        record, runs before_answer() (to simulate events landing mid-wait),
        then writes a response file built by payload_for(request_id)."""
        seen = {}

        def _run():
            deadline = time.time() + 5
            while time.time() < deadline:
                try:
                    current = self.read_record(status_dir, session_id)
                except (OSError, ValueError):
                    current = None
                request_id = current.get("permRequestId") if isinstance(current, dict) else None
                if request_id:
                    seen["id"] = request_id
                    seen["waiting"] = self.read_record(status_dir, session_id)
                    if before_answer is not None:
                        before_answer()
                        seen["after_events"] = self.read_record(status_dir, session_id)
                    body = payload_for(request_id)
                    text = body if isinstance(body, str) else json.dumps(body)
                    name = f"_perm_response_{session_id}_{file_id or request_id}.json"
                    (status_dir / name).write_text(text, encoding="utf-8")
                    return
                time.sleep(0.005)

        thread = threading.Thread(target=_run, daemon=True)
        thread.start()
        return thread, seen

    def run_hook(self, payload=None, session_id="p1"):
        return ws.handle_permission_request(session_id, "C:/x/proj", payload or dict(self.BASH), 42)

    def test_allow_emits_documented_output_and_cleans_up(self, status_dir):
        thread, seen = self.answer_when_waiting(
            status_dir, lambda rid: {"decision": "allow", "requestId": rid}
        )
        output = self.run_hook()
        thread.join(5)

        assert output == {
            "hookSpecificOutput": {
                "hookEventName": "PermissionRequest",
                "decision": {"behavior": "allow"},
            }
        }
        record = self.read_record(status_dir)
        assert record["status"] == "running"
        assert record["alert"] == "" and record["alertChoices"] == []
        assert "permRequestId" not in record and "alertSource" not in record
        assert not list(status_dir.glob("_perm_response_*"))
        assert len(seen["id"]) == 32

    def test_record_shows_full_command_and_choices_while_waiting(self, status_dir):
        thread, seen = self.answer_when_waiting(status_dir, lambda rid: {"decision": "deny", "requestId": rid})
        self.run_hook()
        thread.join(5)
        waiting = seen["waiting"]
        assert waiting["status"] == "permission"
        assert waiting["alertChoices"] == ["allow", "deny"]
        assert "rm -rf build" in waiting["alertFull"]  # never shortened like the tool line
        assert waiting["alertSource"] == ws.ALERT_SOURCE_PERMISSION_REQUEST

    def test_deny_emits_deny_with_message(self, status_dir):
        thread, _ = self.answer_when_waiting(status_dir, lambda rid: {"decision": "deny", "requestId": rid})
        output = self.run_hook()
        thread.join(5)
        decision = output["hookSpecificOutput"]["decision"]
        assert decision == {"behavior": "deny", "message": ws.PERMISSION_DENY_MESSAGE}
        assert self.read_record(status_dir)["status"] == "running"

    def test_always_echoes_only_safe_suggestions(self, status_dir):
        payload = dict(self.BASH)
        payload["permission_suggestions"] = [
            self.ALLOW_RULE,
            {"type": "setMode", "mode": "bypassPermissions", "destination": "session"},
            {"type": "addRules", "rules": [{"toolName": "Bash"}], "behavior": "deny", "destination": "session"},
        ]
        thread, seen = self.answer_when_waiting(status_dir, lambda rid: {"decision": "always", "requestId": rid})
        output = self.run_hook(payload)
        thread.join(5)
        assert seen["waiting"]["alertChoices"] == ["allow", "always", "deny"]
        decision = output["hookSpecificOutput"]["decision"]
        assert decision == {"behavior": "allow", "updatedPermissions": [self.ALLOW_RULE]}

    def test_always_is_ignored_when_no_grant_was_offered(self, status_dir, monkeypatch):
        monkeypatch.setenv(ws.PERMISSION_WAIT_ENV, "0.3")
        thread, _ = self.answer_when_waiting(status_dir, lambda rid: {"decision": "always", "requestId": rid})
        assert self.run_hook() is None
        thread.join(5)

    def test_timeout_gives_no_decision_and_hands_over_to_terminal(self, status_dir, monkeypatch):
        monkeypatch.setenv(ws.PERMISSION_WAIT_ENV, "0.2")
        assert self.run_hook() is None
        record = self.read_record(status_dir)
        # The terminal prompt is now what's waiting: still shown, but with no
        # request id, so no surface offers buttons that can't work.
        assert record["status"] == "permission"
        assert "permRequestId" not in record and record["alertChoices"] == []
        assert "rm -rf build" in record["alertFull"]

    def test_widget_not_running_returns_immediately(self, status_dir, monkeypatch):
        monkeypatch.setattr(ws, "widget_is_running", lambda: False)
        monkeypatch.setenv(ws.PERMISSION_WAIT_ENV, "30")
        started = time.monotonic()
        assert self.run_hook() is None
        assert time.monotonic() - started < 1.0
        record = self.read_record(status_dir)
        assert record["status"] == "permission"
        assert "permRequestId" not in record

    def test_zero_wait_disables_remote_answers(self, status_dir, monkeypatch):
        monkeypatch.setenv(ws.PERMISSION_WAIT_ENV, "0")
        assert self.run_hook() is None
        assert "permRequestId" not in self.read_record(status_dir)

    @pytest.mark.parametrize("payload_for", [
        lambda rid: {"decision": "allow", "requestId": "0" * 32},   # someone else's answer
        lambda rid: {"decision": "allow"},                           # no id at all
        lambda rid: {"decision": "ALLOW", "requestId": rid},         # not exact
        lambda rid: {"decision": "yes", "requestId": rid},
        lambda rid: ["allow", rid],
        lambda rid: "{not json",
    ])
    def test_mismatched_or_malformed_answers_are_ignored(self, status_dir, monkeypatch, payload_for):
        monkeypatch.setenv(ws.PERMISSION_WAIT_ENV, "0.3")
        thread, _ = self.answer_when_waiting(status_dir, payload_for)
        assert self.run_hook() is None
        thread.join(5)
        assert not list(status_dir.glob("_perm_response_*"))  # consumed, not left behind

    def test_answer_in_another_requests_file_is_ignored(self, status_dir, monkeypatch):
        monkeypatch.setenv(ws.PERMISSION_WAIT_ENV, "0.3")
        other = "f" * 32
        thread, _ = self.answer_when_waiting(
            status_dir, lambda rid: {"decision": "allow", "requestId": other}, file_id=other
        )
        assert self.run_hook() is None
        thread.join(5)

    def test_error_mid_wait_gives_no_decision(self, status_dir, monkeypatch):
        def _boom(session_id, request_id):
            raise OSError("disk went away")

        monkeypatch.setattr(ws, "claim_permission_response", _boom)
        assert self.run_hook() is None
        assert "permRequestId" not in self.read_record(status_dir)

    def test_widget_exit_mid_wait_stops_waiting(self, status_dir, monkeypatch):
        calls = iter([True, False])  # running at the start, gone at the first recheck
        monkeypatch.setattr(ws, "widget_is_running", lambda: next(calls, False))
        monkeypatch.setenv(ws.PERMISSION_WAIT_ENV, "30")
        started = time.monotonic()
        assert self.run_hook() is None
        assert time.monotonic() - started < 2.0

    def test_stop_landing_mid_wait_is_not_resurrected(self, status_dir):
        # An out-of-order Stop moves the record on; nothing can answer this
        # request any more, and the hook's cleanup must not write over it.
        thread, _ = self.answer_when_waiting(
            status_dir,
            lambda rid: {"decision": "bogus", "requestId": rid},
            before_answer=lambda: ws.handle_stop("p1", "C:/x/proj", {}, 42),
        )
        assert self.run_hook() is None
        thread.join(5)
        assert self.read_record(status_dir)["status"] == "finished"

    def test_late_async_events_do_not_hide_the_waiting_prompt(self, status_dir):
        def _late_events():
            ws.handle_tool_start("p1", "C:/x/proj", dict(self.BASH), 42)
            ws.handle_tool_complete(
                "p1", "C:/x/proj", {"tool_name": "Read", "tool_input": {"file_path": "a.py"}}, 42
            )
            ws.handle_notification(
                "p1", "C:/x/proj", {"message": "Claude needs your permission to use Bash"}, 42
            )

        thread, seen = self.answer_when_waiting(
            status_dir, lambda rid: {"decision": "allow", "requestId": rid}, before_answer=_late_events
        )
        output = self.run_hook()
        thread.join(5)

        before, after = seen["waiting"], seen["after_events"]
        assert after["status"] == "permission"
        assert after["permRequestId"] == before["permRequestId"]
        assert after["alertFull"] == before["alertFull"]   # no vaguer re-alert
        assert after["updatedAt"] == before["updatedAt"]   # no duplicate Telegram card
        assert output["hookSpecificOutput"]["decision"]["behavior"] == "allow"

    def test_own_tool_completion_clears_a_pending_request(self, status_dir):
        # If the hook was killed (answered in the terminal) its cleanup never
        # ran; the tool actually running is proof the prompt was answered.
        ws.atomic_write(ws.status_path("p1"), {
            "sessionId": "p1", "status": "permission", "updatedAt": 1.0,
            "permRequestId": "a" * 32, "permExpiresAt": 9e18,
            "permToolKey": ws.permission_tool_key("Bash", self.BASH["tool_input"]),
            "alertSource": ws.ALERT_SOURCE_PERMISSION_REQUEST, "alert": "x",
        })
        ws.handle_tool_complete("p1", "C:/x/proj", dict(self.BASH), 42)
        record = self.read_record(status_dir)
        assert record["status"] == "running"
        assert "permRequestId" not in record

    def test_expired_request_no_longer_blocks_tool_start(self, status_dir):
        ws.atomic_write(ws.status_path("p1"), {
            "sessionId": "p1", "status": "permission", "updatedAt": 1.0,
            "permRequestId": "a" * 32, "permExpiresAt": 1.0,
        })
        ws.handle_tool_start("p1", "C:/x/proj", dict(self.BASH), 42)
        record = self.read_record(status_dir)
        assert record["status"] == "running"
        assert "permRequestId" not in record

    def test_stop_landing_during_cleanup_write_is_not_overwritten(self, status_dir, monkeypatch):
        # Stop lands after the cleanup read the record but before it replaced
        # it: the re-check must see "finished" and drop the stale update.
        real_tmp = ws._write_pending_tmp
        fired = []

        def _tmp_then_stop(path, record):
            tmp = real_tmp(path, record)
            if not fired:
                fired.append(True)
                ws.handle_stop("p1", "C:/x/proj", {}, 42)
            return tmp

        monkeypatch.setattr(ws, "_write_pending_tmp", _tmp_then_stop)
        thread, _ = self.answer_when_waiting(status_dir, lambda rid: {"decision": "allow", "requestId": rid})
        output = self.run_hook()
        thread.join(5)
        assert fired
        assert output["hookSpecificOutput"]["decision"]["behavior"] == "allow"
        assert self.read_record(status_dir)["status"] == "finished"
        assert not [p for p in status_dir.iterdir() if ".tmp" in p.name]

    def test_timeout_keeps_updated_at_so_telegram_does_not_realert(self, status_dir, monkeypatch):
        import asyncio
        from unittest.mock import AsyncMock, patch

        import status_store
        from companion.telegram_bridge.watcher import SessionWatcher

        monkeypatch.setattr(status_store, "STATUS_DIR", status_dir)
        telegram_bot = AsyncMock()
        watcher = SessionWatcher(bot=telegram_bot, target_chat_id=1)
        polls = []

        def _poll():
            with patch("companion.health.sensor.health_manager.update", return_value=[]):
                asyncio.run(watcher.poll_once())
            polls.append(True)

        monkeypatch.setenv(ws.PERMISSION_WAIT_ENV, "0.3")
        thread, seen = self.answer_when_waiting(
            status_dir, lambda rid: {"decision": "bogus", "requestId": rid}, before_answer=_poll
        )
        assert self.run_hook() is None
        thread.join(5)
        after = self.read_record(status_dir)
        assert after["updatedAt"] == seen["waiting"]["updatedAt"]
        _poll()  # same prompt, now terminal-only
        assert len(polls) == 2
        assert telegram_bot.send_message.call_count == 1

    @pytest.mark.parametrize("garbage", ["[1, 2]", '"text"', "null", "{broken", b"\xff\xfe\x00"])
    def test_corrupt_status_file_does_not_disable_remote_approval(self, status_dir, garbage):
        status_dir.mkdir(parents=True, exist_ok=True)
        target = status_dir / "p1.json"
        if isinstance(garbage, bytes):
            target.write_bytes(garbage)
        else:
            target.write_text(garbage, encoding="utf-8")
        thread, _ = self.answer_when_waiting(status_dir, lambda rid: {"decision": "allow", "requestId": rid})
        output = self.run_hook()
        thread.join(5)
        assert output["hookSpecificOutput"]["decision"] == {"behavior": "allow"}

    def test_notification_after_timeout_does_not_duplicate_alert(self, status_dir, monkeypatch):
        monkeypatch.setenv(ws.PERMISSION_WAIT_ENV, "0.1")
        self.run_hook()
        before = self.read_record(status_dir)
        ws.handle_notification("p1", "C:/x/proj", {"message": "Claude needs your permission to use Bash"}, 42)
        assert self.read_record(status_dir) == before

    def test_notification_alone_still_marks_permission(self, status_dir):
        # Sandbox network prompts (and old installs) only ever send Notification.
        ws.handle_tool_start("p2", "C:/x/proj", dict(self.BASH), 42)
        ws.handle_notification("p2", "C:/x/proj", {"message": "Claude needs your permission"}, 42)
        record = self.read_record(status_dir, "p2")
        assert record["status"] == "permission"
        assert "permRequestId" not in record

    def test_main_prints_exactly_the_decision_json(self, status_dir, monkeypatch, capsys):
        monkeypatch.setattr(ws, "find_stable_ancestor_pid", lambda pid: pid)
        monkeypatch.setattr(ws.sys, "argv", ["widget_status.py", "permission-request"])
        stdin = dict(self.BASH, session_id="p1", cwd="C:/x/proj", hook_event_name="PermissionRequest")
        monkeypatch.setattr(ws.sys, "stdin", io.StringIO(json.dumps(stdin)))
        thread, _ = self.answer_when_waiting(status_dir, lambda rid: {"decision": "allow", "requestId": rid})
        ws.main()
        thread.join(5)
        out = capsys.readouterr().out
        assert json.loads(out)["hookSpecificOutput"]["decision"] == {"behavior": "allow"}

    def test_main_prints_nothing_without_a_decision(self, status_dir, monkeypatch, capsys):
        monkeypatch.setattr(ws, "widget_is_running", lambda: False)
        monkeypatch.setattr(ws, "find_stable_ancestor_pid", lambda pid: pid)
        monkeypatch.setattr(ws.sys, "argv", ["widget_status.py", "permission-request"])
        monkeypatch.setattr(ws.sys, "stdin", io.StringIO(json.dumps(dict(self.BASH, session_id="p1"))))
        ws.main()
        assert capsys.readouterr().out == ""


class TestSafePermissionSuggestions:
    RULE = {"toolName": "Bash", "ruleContent": "npm test"}

    def test_rebuilds_entries_from_known_keys_only(self):
        entries = [
            {"type": "addRules", "rules": [dict(self.RULE, mode="bypassPermissions")],
             "behavior": "allow", "destination": "localSettings", "mode": "bypassPermissions", "extra": 1},
            {"type": "addDirectories", "directories": ["C:/x"], "destination": "session", "behavior": "deny"},
            {"type": "setMode", "mode": "acceptEdits", "destination": "session", "rules": [self.RULE]},
        ]
        assert ws.safe_permission_suggestions(entries) == [
            {"type": "addRules", "rules": [self.RULE], "behavior": "allow", "destination": "localSettings"},
            {"type": "addDirectories", "directories": ["C:/x"], "destination": "session"},
            {"type": "setMode", "mode": "acceptEdits", "destination": "session"},
        ]

    @pytest.mark.parametrize("destination", ["projectSettings", "userSettings", None, "", ["session"]])
    def test_only_session_and_local_destinations(self, destination):
        entry = {"type": "addRules", "rules": [self.RULE], "behavior": "allow"}
        if destination is not None:
            entry["destination"] = destination
        assert ws.safe_permission_suggestions([entry]) == []

    @pytest.mark.parametrize("entry", [
        {"type": "setMode", "mode": "bypassPermissions", "destination": "session"},
        {"type": "setMode", "mode": "dontAsk", "destination": "session"},
        {"type": "addRules", "rules": [{"toolName": "Bash"}], "behavior": "deny", "destination": "session"},
        {"type": "addRules", "rules": [{"toolName": "Bash"}], "behavior": "ask", "destination": "session"},
        {"type": "replaceRules", "rules": [], "behavior": "allow", "destination": "session"},
        {"type": "removeRules", "rules": [{"toolName": "Bash"}], "behavior": "deny", "destination": "session"},
        {"type": "removeDirectories", "directories": ["C:/x"], "destination": "session"},
        {"type": "addRules", "rules": [], "behavior": "allow", "destination": "session"},
        {"type": "addRules", "rules": [{"toolName": 5}], "behavior": "allow", "destination": "session"},
        {"type": "addRules", "rules": [{"toolName": "Bash", "ruleContent": ["x"]}], "behavior": "allow",
         "destination": "session"},
        {"type": "addRules", "rules": "Bash", "behavior": "allow", "destination": "session"},
        {"type": "addDirectories", "directories": "C:/x", "destination": "session"},
        {"type": "addDirectories", "directories": ["C:/x", 3], "destination": "session"},
        "addRules",
    ])
    def test_rejects_unsafe_or_malformed_entries(self, entry):
        assert ws.safe_permission_suggestions([entry]) == []

    def test_whole_tool_rule_without_rule_content_is_kept_as_suggested(self):
        entry = {"type": "addRules", "rules": [{"toolName": "mcp__x__y"}], "behavior": "allow",
                 "destination": "session"}
        assert ws.safe_permission_suggestions([entry]) == [entry]


class TestPermissionHelpers:
    @pytest.mark.parametrize("raw,expected", [
        (None, ws.DEFAULT_PERMISSION_WAIT_SECONDS),
        ("", ws.DEFAULT_PERMISSION_WAIT_SECONDS),
        ("abc", ws.DEFAULT_PERMISSION_WAIT_SECONDS),
        ("nan", ws.DEFAULT_PERMISSION_WAIT_SECONDS),
        ("-5", 0.0),
        ("7.5", 7.5),
        ("100000", ws.MAX_PERMISSION_WAIT_SECONDS),
        ("inf", ws.MAX_PERMISSION_WAIT_SECONDS),
    ])
    def test_wait_seconds_env_is_parsed_and_clamped(self, monkeypatch, raw, expected):
        if raw is None:
            monkeypatch.delenv(ws.PERMISSION_WAIT_ENV, raising=False)
        else:
            monkeypatch.setenv(ws.PERMISSION_WAIT_ENV, raw)
        assert ws.permission_wait_seconds() == expected

    def test_widget_is_running_needs_a_live_python_lock_owner(self, status_dir):
        status_dir.mkdir(parents=True, exist_ok=True)
        lock = status_dir / ws.WIDGET_LOCK_NAME
        assert ws.widget_is_running() is False  # no lock file

        lock.write_text("not-a-pid\npythonw\nHOST\n", encoding="utf-8")
        assert ws.widget_is_running() is False

        lock.write_text("4294967290\npythonw\nHOST\n", encoding="utf-8")
        assert ws.widget_is_running() is False  # no such process

        # pytest itself runs under python.exe, so its own pid counts as live.
        lock.write_text(f"{os.getpid()}\npythonw\nHOST\n", encoding="utf-8")
        assert ws.widget_is_running() is True

    def test_describe_permission_request_keeps_the_full_command(self):
        text, cut = ws.describe_permission_request("Bash", {"command": 'cd "C:/a/b" && rm -rf build'})
        assert 'cd "C:/a/b" && rm -rf build' in text
        assert cut is False
        # The one-line version for the row; tests/test_permission_text.py covers the full text.
        assert ws.summarize_permission_request("Edit", {"file_path": "C:/x/app.py"}) == "Edit: C:/x/app.py"
        assert ws.summarize_permission_request("", None) == "Claude wants to use a tool"

