"""Tests for the Antigravity hook script (hooks/antigravity_status.py)."""

import json
import time
import pytest

import antigravity_status as ags


@pytest.fixture
def status_dir(tmp_path, monkeypatch):
    directory = tmp_path / "widget-status"
    monkeypatch.setattr(ags, "STATUS_DIR", directory)
    return directory


class TestDescribeToolUse:
    def test_view_file(self):
        assert (
            ags.describe_tool_use("view_file", {"AbsolutePath": "C:/proj/README.md"})
            == "Reading README.md"
        )

    def test_replace_file_content(self):
        assert (
            ags.describe_tool_use("replace_file_content", {"TargetFile": "C:/proj/app.py"})
            == "Editing app.py"
        )

    def test_write_to_file(self):
        assert (
            ags.describe_tool_use("write_to_file", {"TargetFile": "C:/proj/new.py"})
            == "Writing new.py"
        )

    def test_run_command_shortens_cd(self):
        cmd = 'cd "C:/Users/dev/Desktop/Claude_space/widget" && pytest tests/'
        assert (
            ags.describe_tool_use("run_command", {"CommandLine": cmd})
            == "cd widget/ && pytest tests/"
        )

    def test_run_command_plain(self):
        assert (
            ags.describe_tool_use("run_command", {"CommandLine": "npm test"})
            == "Running npm test"
        )

    def test_grep_search(self):
        assert (
            ags.describe_tool_use("grep_search", {"Query": "def handle_stop"})
            == "Searching for def handle_stop"
        )

    def test_find_by_name(self):
        assert (
            ags.describe_tool_use("find_by_name", {"Pattern": "*.py"})
            == "Finding *.py"
        )

    def test_read_url_content(self):
        assert (
            ags.describe_tool_use("read_url_content", {"Url": "https://example.com/api"})
            == "Fetching https://example.com/api"
        )

    def test_search_web(self):
        assert (
            ags.describe_tool_use("search_web", {"query": "python PySide6 docs"})
            == "Searching python PySide6 docs"
        )

    def test_invoke_subagent(self):
        subagents = [{"Role": "Codebase Researcher", "TypeName": "research"}]
        assert (
            ags.describe_tool_use("invoke_subagent", {"Subagents": subagents})
            == "Delegating: Codebase Researcher"
        )

    def test_define_subagent(self):
        assert (
            ags.describe_tool_use("define_subagent", {"name": "debugger"})
            == "Defining subagent debugger"
        )

    def test_manage_subagents(self):
        assert (
            ags.describe_tool_use("manage_subagents", {"Action": "list"})
            == "Managing subagents (list)"
        )

    def test_manage_task(self):
        assert (
            ags.describe_tool_use("manage_task", {"Action": "kill"})
            == "Managing task (kill)"
        )

    def test_schedule(self):
        assert ags.describe_tool_use("schedule", {}) == "Scheduling task"

    def test_ask_question(self):
        assert ags.describe_tool_use("ask_question", {}) == "Asking a question"

    def test_generate_image(self):
        assert (
            ags.describe_tool_use("generate_image", {"ImageName": "app_mockup"})
            == "Generating image app_mockup"
        )

    def test_unknown_tool_fallback(self):
        assert ags.describe_tool_use("custom_mcp_tool", {}) == "Using custom_mcp_tool"


class TestExtractLatestPrompt:
    def test_extracts_user_request_tag(self, tmp_path):
        transcript = tmp_path / "transcript.jsonl"
        lines = [
            json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>\nfix the tests\n</USER_REQUEST>\n<META>data</META>"}),
            json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "tool_calls": []}),
        ]
        transcript.write_text("\n".join(lines), encoding="utf-8")
        assert ags.extract_latest_prompt(transcript) == "fix the tests"

    def test_extracts_plain_user_input(self, tmp_path):
        transcript = tmp_path / "transcript.jsonl"
        lines = [
            json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "hello world"}),
        ]
        transcript.write_text("\n".join(lines), encoding="utf-8")
        assert ags.extract_latest_prompt(transcript) == "hello world"

    def test_missing_transcript_returns_empty(self, tmp_path):
        assert ags.extract_latest_prompt(tmp_path / "missing.jsonl") == ""
        assert ags.extract_latest_prompt(None) == ""


class TestFindStableAncestorPid:
    def test_walks_up_to_antigravity_exe(self, monkeypatch):
        processes = {
            100: (50, "cmd.exe"),
            50: (10, "antigravity.exe"),
            10: (1, "powershell.exe"),
        }
        monkeypatch.setattr(ags, "_snapshot_processes", lambda: processes)
        assert ags.find_stable_ancestor_pid(100) == 50

    def test_walks_up_to_agy_exe(self, monkeypatch):
        processes = {
            100: (50, "cmd.exe"),
            50: (10, "agy.exe"),
            10: (1, "powershell.exe"),
        }
        monkeypatch.setattr(ags, "_snapshot_processes", lambda: processes)
        assert ags.find_stable_ancestor_pid(100) == 50


class TestHandlers:
    @pytest.fixture(autouse=True)
    def no_real_widget_spawn(self, monkeypatch):
        monkeypatch.setattr(ags, "spawn_widget", lambda: None)

    def read_record(self, status_dir, session_id):
        return json.loads((status_dir / f"{session_id}.json").read_text(encoding="utf-8"))

    def test_lifecycle_pre_invocation_tool_use_stop(self, status_dir, tmp_path, capsys):
        transcript = tmp_path / "transcript.jsonl"
        lines = [
            json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "<USER_REQUEST>build the app</USER_REQUEST>"}),
        ]
        transcript.write_text("\n".join(lines), encoding="utf-8")

        # 1. PreInvocation
        payload_inv = {
            "conversationId": "conv-1",
            "workspacePaths": ["C:/projects/myapp"],
            "transcriptPath": str(transcript),
            "modelName": "Gemini 3.7 Flash",
        }
        ags.handle_pre_invocation("conv-1", "C:/projects/myapp", payload_inv, 123)
        captured = capsys.readouterr()
        assert json.loads(captured.out) == {"injectSteps": []}

        record = self.read_record(status_dir, "conv-1")
        assert record["status"] == "running"
        assert record["tool"] == "antigravity"
        assert record["project"] == "myapp"
        assert record["task"] == "build the app"
        assert record["model"] == "Gemini 3.7 Flash"
        assert record["shellPid"] == 123

        # 2. PreToolUse
        payload_tool = {
            "conversationId": "conv-1",
            "toolCall": {
                "name": "replace_file_content",
                "args": {"TargetFile": "C:/projects/myapp/main.py"},
            },
        }
        ags.handle_pre_tool_use("conv-1", "C:/projects/myapp", payload_tool, 123)
        captured = capsys.readouterr()
        assert json.loads(captured.out) == {"decision": "allow"}

        record = self.read_record(status_dir, "conv-1")
        assert record["currentTool"] == "replace_file_content"
        assert record["currentToolDetail"] == "Editing main.py"

        # 3. PostToolUse
        payload_post = {"conversationId": "conv-1"}
        ags.handle_post_tool_use("conv-1", "C:/projects/myapp", payload_post, 123)
        captured = capsys.readouterr()
        assert json.loads(captured.out) == {}

        # 4. Stop
        payload_stop = {
            "conversationId": "conv-1",
            "modelName": "Gemini 3.7 Flash",
        }
        ags.handle_stop("conv-1", "C:/projects/myapp", payload_stop, 123)
        captured = capsys.readouterr()
        assert json.loads(captured.out) == {"decision": "allow"}

        record = self.read_record(status_dir, "conv-1")
        assert record["status"] == "finished"
        assert record["currentTool"] == ""
        assert record["currentToolDetail"] == ""


class TestTokenEstimation:
    def test_estimate_tokens_basic(self):
        assert ags.estimate_tokens("") == 0
        assert ags.estimate_tokens(None) == 0
        tokens = ags.estimate_tokens("hello world this is a test")
        assert tokens > 0

    def test_estimate_tokens_fallback_without_tiktoken(self, monkeypatch):
        monkeypatch.setattr(ags, "_TIKTOKEN_ENCODER", None)
        assert ags.estimate_tokens("12345678") == 2
        assert ags.estimate_tokens("") == 0

    def test_step_tokens_planner_response(self):
        step = {
            "type": "PLANNER_RESPONSE",
            "thinking": "Thinking about the solution",
            "content": "Here is the response",
            "tool_calls": [
                {"name": "view_file", "args": {"AbsolutePath": "C:/a.py"}}
            ],
        }
        inp, out = ags._step_tokens(step)
        assert inp == 0
        assert out > 0

    def test_step_tokens_user_input_and_generic(self):
        user_step = {"type": "USER_INPUT", "content": "hello"}
        tool_step = {"type": "GENERIC", "content": "file contents here"}
        u_in, u_out = ags._step_tokens(user_step)
        assert u_in > 0
        assert u_out == 0
        t_in, t_out = ags._step_tokens(tool_step)
        assert t_in > 0
        assert t_out == 0


class TestTranscriptTokens:
    def test_multi_turn_token_summing(self, tmp_path):
        transcript = tmp_path / "transcript_full.jsonl"
        turn1_steps = [
            json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "turn 1 prompt"}),
            json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "thinking": "plan 1", "tool_calls": [{"name": "cmd", "args": {}}]}),
            json.dumps({"step_index": 2, "type": "GENERIC", "content": "cmd output"}),
            json.dumps({"step_index": 3, "type": "PLANNER_RESPONSE", "content": "turn 1 done"}),
        ]
        transcript.write_text("\n".join(turn1_steps) + "\n", encoding="utf-8")
        turn1_offset = ags.find_latest_turn_offset(str(transcript))
        assert turn1_offset == 0

        tokens_t1 = ags.sum_turn_tokens(str(transcript), turn1_offset)
        assert tokens_t1 is not None
        assert tokens_t1["input"] > 0
        assert tokens_t1["output"] > 0

        turn2_offset = transcript.stat().st_size
        turn2_steps = [
            json.dumps({"step_index": 4, "type": "USER_INPUT", "content": "turn 2 prompt"}),
            json.dumps({"step_index": 5, "type": "PLANNER_RESPONSE", "content": "turn 2 done"}),
        ]
        with open(transcript, "a", encoding="utf-8") as f:
            f.write("\n".join(turn2_steps) + "\n")

        # Turn 2 sum should only count turn 2 steps
        tokens_t2 = ags.sum_turn_tokens(str(transcript), turn2_offset)
        assert tokens_t2 is not None
        assert tokens_t2["input"] < tokens_t1["input"]  # t2 only has 1 user prompt, t1 had prompt + tool output

        # Context tokens should sum everything
        ctx = ags.latest_context_size(str(transcript))
        assert ctx == tokens_t1["input"] + tokens_t1["output"] + tokens_t2["input"] + tokens_t2["output"]

    def test_handle_stop_populates_tokens(self, status_dir, tmp_path, capsys, monkeypatch):
        monkeypatch.setattr(ags, "spawn_widget", lambda: None)
        transcript = tmp_path / "transcript_full.jsonl"
        steps = [
            json.dumps({"step_index": 0, "type": "USER_INPUT", "content": "write code"}),
            json.dumps({"step_index": 1, "type": "PLANNER_RESPONSE", "content": "done"}),
        ]
        transcript.write_text("\n".join(steps) + "\n", encoding="utf-8")

        ags.handle_pre_invocation(
            "sess-tok",
            "C:/proj",
            {"conversationId": "sess-tok", "transcriptPath": str(transcript)},
            100,
        )
        capsys.readouterr()

        ags.handle_stop(
            "sess-tok",
            "C:/proj",
            {"conversationId": "sess-tok", "transcriptPath": str(transcript)},
            100,
        )
        capsys.readouterr()

        record = json.loads((status_dir / "sess-tok.json").read_text(encoding="utf-8"))
        assert record["tokens"]["input"] > 0
        assert record["tokens"]["output"] > 0
        assert record["contextTokens"] > 0



MINE = "0123456789abcdef0123456789abcdef"
OTHER = "fedcba9876543210fedcba9876543210"


class TestPermissionNonce:
    """A response must echo the current request's nonce: an answer written
    after the hook timed out must never answer the next gated tool call."""

    @pytest.fixture(autouse=True)
    def gated(self, status_dir, monkeypatch):
        status_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(ags, "spawn_widget", lambda: None)
        monkeypatch.setattr(ags, "PERMISSION_GATED_TOOLS", {"run_command"})
        monkeypatch.setattr(ags, "PERM_POLL_TIMEOUT", 0.3)
        monkeypatch.setattr(ags, "PERM_POLL_INTERVAL", 0.02)

    def response_path(self, status_dir, request_id=MINE):
        return status_dir / f"_perm_response_conv-1_{request_id}.json"

    def run_gated(self, capsys):
        payload = {"toolCall": {"name": "run_command", "args": {"CommandLine": "rm -rf /"}}}
        ags.handle_pre_tool_use("conv-1", "C:/p", payload, 1)
        return json.loads(capsys.readouterr().out)["decision"]

    def test_mismatched_response_is_ignored_and_consumed(self, status_dir):
        # Right file name, wrong nonce inside: still not an answer.
        self.response_path(status_dir).write_text(
            json.dumps({"decision": "allow", "requestId": OTHER}), encoding="utf-8"
        )
        assert ags._wait_for_perm_response("conv-1", MINE) == "deny"
        assert not self.response_path(status_dir).exists()

    @pytest.mark.parametrize("content", ['["allow"]', '"allow"', "{not json", '{"decision": "allow"}'])
    def test_malformed_or_unbound_response_denies(self, status_dir, content):
        self.response_path(status_dir).write_text(content, encoding="utf-8")
        assert ags._wait_for_perm_response("conv-1", MINE) == "deny"

    def test_only_exact_allow_approves(self, status_dir):
        self.response_path(status_dir).write_text(
            json.dumps({"decision": "ALLOW", "requestId": MINE}), encoding="utf-8"
        )
        assert ags._wait_for_perm_response("conv-1", MINE) == "allow"
        self.response_path(status_dir).write_text(
            json.dumps({"decision": "always", "requestId": MINE}), encoding="utf-8"
        )
        assert ags._wait_for_perm_response("conv-1", MINE) == "deny"

    def test_stale_file_cannot_answer_next_request(self, status_dir, capsys, monkeypatch):
        ids = iter([OTHER, MINE])
        monkeypatch.setattr(ags, "_new_perm_request_id", lambda: next(ids))

        # Request 1 times out unanswered.
        assert self.run_gated(capsys) == "deny"
        # The user's late click lands after the timeout...
        late = self.response_path(status_dir, OTHER)
        late.write_text(json.dumps({"decision": "allow", "requestId": OTHER}), encoding="utf-8")
        # ...and must not approve request 2.
        assert self.run_gated(capsys) == "deny"
        assert not self.response_path(status_dir, MINE).exists()

    def test_matching_response_during_wait_allows(self, status_dir, capsys, monkeypatch):
        import threading

        monkeypatch.setattr(ags, "PERM_POLL_TIMEOUT", 5.0)
        record_path = status_dir / "conv-1.json"

        def answer_when_pending():
            deadline = time.time() + 4
            while time.time() < deadline:
                try:
                    record = json.loads(record_path.read_text(encoding="utf-8"))
                except (OSError, ValueError):
                    record = {}
                if record.get("status") == "permission" and record.get("permRequestId"):
                    self.response_path(status_dir, record["permRequestId"]).write_text(
                        json.dumps({"decision": "allow", "requestId": record["permRequestId"]}),
                        encoding="utf-8",
                    )
                    return
                time.sleep(0.01)

        t = threading.Thread(target=answer_when_pending)
        t.start()
        assert self.run_gated(capsys) == "allow"
        t.join()

        record = json.loads(record_path.read_text(encoding="utf-8"))
        assert record["status"] == "running"
        assert record["permRequestId"] == ""

    def test_gated_tool_fails_closed_on_internal_error(self, status_dir, capsys, monkeypatch):
        def boom(*args, **kwargs):
            raise RuntimeError("unexpected")
        monkeypatch.setattr(ags, "_wait_for_perm_response", boom)
        assert self.run_gated(capsys) == "deny"

    def test_session_exposes_request_id(self, status_dir, monkeypatch):
        import status_store

        monkeypatch.setattr(status_store, "STATUS_DIR", status_dir)
        (status_dir / "conv-9.json").write_text(json.dumps({
            "sessionId": "conv-9", "status": "permission", "updatedAt": time.time(),
            "permRequestId": "abc",
        }), encoding="utf-8")
        assert status_store.get_sessions()[0].perm_request_id == "abc"


class TestFailClosedMain:
    """PreToolUse errors must deny when the tool is (or might be) gated;
    only a tool positively identified as not gated may fail open."""

    @pytest.fixture(autouse=True)
    def env(self, status_dir, monkeypatch):
        status_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(ags, "spawn_widget", lambda: None)
        monkeypatch.setattr(ags, "find_stable_ancestor_pid", lambda pid: 1)
        monkeypatch.setattr(ags, "PERMISSION_GATED_TOOLS", {"run_command"})
        monkeypatch.setattr(ags, "PERM_POLL_TIMEOUT", 0.1)
        monkeypatch.setattr(ags, "PERM_POLL_INTERVAL", 0.02)

    def run_main(self, monkeypatch, capsys, payload, event="PreToolUse"):
        import io

        raw = payload if isinstance(payload, str) else json.dumps(payload)
        monkeypatch.setattr(ags.sys, "stdin", io.StringIO(raw))
        ags.main(event)
        lines = [l for l in capsys.readouterr().out.splitlines() if l.strip()]
        assert len(lines) == 1, lines  # exactly one answer, never two
        return json.loads(lines[0])

    def test_non_string_workspace_path_denies(self, monkeypatch, capsys):
        payload = {"conversationId": "abc", "workspacePaths": [123], "toolCall": {"name": "run_command"}}
        assert self.run_main(monkeypatch, capsys, payload) == {"decision": "deny"}

    def test_corrupt_status_file_denies(self, status_dir, monkeypatch, capsys):
        (status_dir / "abc.json").write_text("[1]", encoding="utf-8")
        payload = {"conversationId": "abc", "toolCall": {"name": "run_command"}}
        assert self.run_main(monkeypatch, capsys, payload) == {"decision": "deny"}

    def test_missing_session_id_denies_gated(self, monkeypatch, capsys):
        payload = {"toolCall": {"name": "run_command"}}
        assert self.run_main(monkeypatch, capsys, payload) == {"decision": "deny"}

    @pytest.mark.parametrize("payload", [
        {"conversationId": "abc"},                                  # no tool at all
        {"conversationId": "abc", "toolCall": "run_command"},       # not an object
        {"conversationId": "abc", "toolCall": {"name": ["run_command"]}},
        "not json",
        "[1, 2]",
    ])
    def test_undeterminable_tool_denies(self, monkeypatch, capsys, payload):
        assert self.run_main(monkeypatch, capsys, payload) == {"decision": "deny"}

    def test_exception_before_gate_denies_gated_but_allows_ungated(self, monkeypatch, capsys):
        def boom(*args, **kwargs):
            raise RuntimeError("disk on fire")
        monkeypatch.setattr(ags, "load_or_create", boom)
        gated = {"conversationId": "abc", "toolCall": {"name": "run_command"}}
        ungated = {"conversationId": "abc", "toolCall": {"name": "view_file"}}
        assert self.run_main(monkeypatch, capsys, gated) == {"decision": "deny"}
        assert self.run_main(monkeypatch, capsys, ungated) == {"decision": "allow"}

    def test_gating_disabled_keeps_never_lock_out(self, monkeypatch, capsys):
        monkeypatch.setattr(ags, "PERMISSION_GATED_TOOLS", set())
        assert self.run_main(monkeypatch, capsys, {"toolCall": {"name": "run_command"}}) == {"decision": "allow"}

    @pytest.mark.parametrize("event", ["pre-tool-use", "pretooluse", "pre_tool_use", "PRETOOLUSE"])
    def test_event_spellings_cannot_skip_the_gate(self, monkeypatch, capsys, event):
        payload = {"conversationId": "abc", "toolCall": {"name": "run_command"}}
        assert self.run_main(monkeypatch, capsys, payload, event=event) == {"decision": "deny"}

    def test_script_process_denies_and_exits_zero_fast(self, tmp_path):
        import os
        import subprocess
        import sys
        import time as _time

        env = dict(os.environ, AGY_GATED_TOOLS="run_command", STATUS_DIR=str(tmp_path))
        started = _time.time()
        proc = subprocess.run(
            [sys.executable, str(ags.HOOK_DIR / "antigravity_status.py"), "PreToolUse"],
            input=json.dumps({"workspacePaths": [123], "toolCall": {"name": "run_command"}}),
            capture_output=True, text=True, env=env, timeout=60,
        )
        assert proc.returncode == 0
        assert json.loads(proc.stdout.strip()) == {"decision": "deny"}
        # tiktoken is no longer loaded at import (it used to cost ~10s).
        assert _time.time() - started < 8


class TestHookPerformanceAndConcurrency:
    def test_tiktoken_not_loaded_at_import(self):
        import subprocess
        import sys

        code = (
            "import sys; sys.path.insert(0, %r); import antigravity_status as a; "
            "print(a._TIKTOKEN_ENCODER is a._ENCODER_UNLOADED, 'tiktoken' in sys.modules)"
        ) % str(ags.HOOK_DIR)
        out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=60)
        assert out.stdout.split() == ["True", "False"]

    def test_concurrent_requests_do_not_consume_each_others_answers(self, status_dir, monkeypatch):
        status_dir.mkdir(parents=True, exist_ok=True)
        monkeypatch.setattr(ags, "PERM_POLL_TIMEOUT", 0.3)
        first, second = "1" * 32, "2" * 32
        for rid, decision in ((first, "allow"), (second, "deny")):
            ags._perm_response_path("conv-1", rid).write_text(
                json.dumps({"decision": decision, "requestId": rid}), encoding="utf-8"
            )
        assert ags._wait_for_perm_response("conv-1", second) == "deny"
        assert ags._wait_for_perm_response("conv-1", first) == "allow"

    def test_sweep_removes_only_old_leftovers(self, status_dir):
        import os

        status_dir.mkdir(parents=True, exist_ok=True)
        old = ags._perm_response_path("conv-1", "3" * 32)
        fresh = ags._perm_response_path("conv-1", "4" * 32)
        old.write_text("{}", encoding="utf-8")
        fresh.write_text("{}", encoding="utf-8")
        past = time.time() - ags.PERM_STALE_AFTER_SECONDS - 5
        os.utime(old, (past, past))
        ags._sweep_stale_perm_responses("conv-1")
        assert not old.exists() and fresh.exists()
