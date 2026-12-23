from datetime import datetime, timezone
import io
import json
import os

import pytest

from companion import session_learner as sl
from companion import session_parsers as sp
from companion import session_vault
from companion.brain import llm, memory

BASE = 1_800_000_000.0
IDLE = 20 * 60
SECRET = "sk" + "-ant-" + "api03-abcdefghijklmnop1234567890"


def iso(ts):
    return datetime.fromtimestamp(ts, timezone.utc).isoformat().replace("+00:00", "Z")


class Clock:
    def __init__(self, now):
        self.now = now

    def __call__(self):
        return self.now


class FakeLLM:
    DEFAULT_CHAT_MODEL = "llama3.1:8b"

    def __init__(self):
        self.available = True
        self.installed = ["llama3.1:8b"]
        self.calls = []
        self.fail = False
        self.done_reasons = []  # consumed one per call; empty -> "stop"
        self.answer = "TITLE: Added retry to uploader\n**Worked on**\n- Retry logic\n**Files**\n- upload.py"

    def is_ollama_available(self):
        return self.available

    def resolve_installed_model(self, preferred=None):
        return llm.resolve_installed_model(preferred, installed=self.installed)

    def query_rafiq(self, system_prompt, user_prompt, **kwargs):
        self.calls.append({"system": system_prompt, "user": user_prompt, **kwargs})
        if self.fail:
            raise ConnectionError("ollama down")
        reason = self.done_reasons.pop(0) if self.done_reasons else "stop"
        return (self.answer, reason) if kwargs.get("with_meta") else self.answer


class Harness:
    def __init__(self, tmp_path):
        self.home = tmp_path / "home"
        self.appdata = tmp_path / "appdata"
        self.vault = tmp_path / "vault"
        self.status = tmp_path / "status"
        self.db = tmp_path / "brain.db"
        self.cfg = tmp_path / "config.json"
        self.vault.mkdir()
        self.status.mkdir()
        (self.appdata / "obsidian").mkdir(parents=True)
        (self.appdata / "obsidian" / "obsidian.json").write_text(
            json.dumps({"vaults": {"v": {"path": str(self.vault)}}}), encoding="utf-8")
        self.clock = Clock(BASE)
        self.llm = FakeLLM()
        self.learner = sl.SessionLearner(
            db_path=self.db, config_path=self.cfg, home=self.home, status_dir=self.status,
            appdata=self.appdata, llm_module=self.llm, clock=self.clock,
        )

    def claude_path(self, sid="11111111-aaaa-bbbb-cccc-222222222222"):
        return self.home / ".claude" / "projects" / "C--Users-me-code-widget" / f"{sid}.jsonl"

    def write_claude(self, entries, sid="11111111-aaaa-bbbb-cccc-222222222222", mtime=None, mode="w"):
        path = self.claude_path(sid)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, mode, encoding="utf-8", newline="\n") as handle:
            for entry in entries:
                handle.write(entry + "\n")
        if mtime is not None:
            os.utime(path, (mtime, mtime))
        return path

    def notes(self):
        return memory.get_developer_notes(db_path=self.db)

    def vault_files(self):
        return sorted((self.vault / "Rafiq Sessions").rglob("*.md")) if (self.vault / "Rafiq Sessions").exists() else []

    def first_tick(self):
        """The very first tick records enabled_at = BASE."""
        assert self.learner.tick() == sl.RESULT_NOTHING

    def go_idle(self, last_write_ts):
        self.clock.now = last_write_ts + IDLE + 60


@pytest.fixture
def h(tmp_path):
    return Harness(tmp_path)


def user(uuid, text, ts, cwd=r"C:\Users\me\code\widget"):
    return json.dumps({"type": "user", "uuid": uuid, "timestamp": iso(ts), "cwd": cwd,
                       "message": {"role": "user", "content": text}})


def assistant(text, ts, tools=(), cwd=r"C:\Users\me\code\widget"):
    blocks = [{"type": "text", "text": text}] if text else []
    blocks += [{"type": "tool_use", "name": n, "input": a} for n, a in tools]
    return json.dumps({"type": "assistant", "uuid": f"a{ts}", "timestamp": iso(ts), "cwd": cwd,
                       "message": {"role": "assistant", "content": blocks}})


def worked_session(start=BASE + 60, tag=""):
    return [
        user(f"{tag}p1", "add a retry to the uploader", start),
        assistant("Adding retry", start + 10, [("Edit", {"file_path": r"C:\Users\me\code\widget\upload.py"})]),
        user(f"{tag}p2", "make the retry count configurable", start + 60),
        assistant("Done", start + 70, [("Bash", {"command": "pytest -q"})]),
    ]


# --- discovery / readiness -------------------------------------------------

def test_discovery_finds_only_top_level_claude_and_antigravity_transcripts(tmp_path):
    projects = tmp_path / ".claude" / "projects" / "slug"
    for rel in ("a.jsonl", "subagents/agent-1.jsonl", "a/subagents/x.jsonl", "notes.txt"):
        (projects / rel).parent.mkdir(parents=True, exist_ok=True)
        (projects / rel).write_text("{}", encoding="utf-8")
    logs = tmp_path / ".gemini" / "antigravity" / "brain" / "conv-1" / ".system_generated" / "logs"
    logs.mkdir(parents=True)
    for name in ("transcript.jsonl", "transcript_full.jsonl"):
        (logs / name).write_text("{}", encoding="utf-8")
    (logs / "chunks").mkdir()
    (logs / "chunks" / "c.jsonl").write_text("{}", encoding="utf-8")

    found = sl.discover_transcripts(("claude", "antigravity"), home=tmp_path)

    assert [(f["tool"], f["session_id"]) for f in found] == [("claude", "a"), ("antigravity", "conv-1")]
    assert [f["tool"] for f in sl.discover_transcripts(("claude",), home=tmp_path)] == ["claude"]


def test_is_ready_matrix():
    state = {"progress": 100, "last_mtime": 5000.0}
    ready = dict(mtime=5000.0, size=200, state=None, now=5000.0 + IDLE + 1, idle_seconds=IDLE,
                 enabled_at=1000.0, is_live=False)
    assert sl.is_ready(**ready)
    assert not sl.is_ready(**{**ready, "now": 5000.0 + IDLE - 1})                # not idle long enough
    assert not sl.is_ready(**{**ready, "mtime": 900.0})                          # older than enabled_at
    assert not sl.is_ready(**{**ready, "is_live": True})                         # session still running
    assert not sl.is_ready(**{**ready, "state": state})                          # nothing new since last pass
    assert sl.is_ready(**{**ready, "state": state, "mtime": 6000.0, "now": 6000.0 + IDLE + 1})
    assert sl.is_ready(**{**ready, "state": {"progress": 999, "last_mtime": 5000.0}})  # file shrank


# --- end to end ------------------------------------------------------------

def test_idle_session_is_summarized_to_sqlite_and_vault_once(h):
    h.first_tick()
    h.write_claude(worked_session(), mtime=BASE + 200)
    h.clock.now = BASE + 200 + IDLE - 5
    assert h.learner.tick() == sl.RESULT_NOTHING and not h.llm.calls   # not idle yet

    h.go_idle(BASE + 200)
    assert h.learner.tick() == sl.RESULT_SUMMARIZED

    (note,) = h.notes()
    assert note["title"] == "widget: Added retry to uploader"
    assert "Retry logic" in note["content"]
    assert note["tags"] == "session-summary,claude,widget"
    assert note["source"] == "session:claude"
    (vault_file,) = h.vault_files()
    assert vault_file.parent.name == "widget" and vault_file.name.endswith(" 11111111.md")
    text = vault_file.read_text(encoding="utf-8")
    assert text.startswith("---\n") and 'tool: "claude"' in text and "# widget: Added retry to uploader" in text

    call = h.llm.calls[0]
    assert call["num_ctx"] == sl.SUMMARY_NUM_CTX and call["temperature"] == 0.2
    assert call["num_predict"] == sl.SUMMARY_NUM_PREDICT
    assert call["think"] is False and call["model_override"] == "llama3.1:8b"
    assert "upload.py" in call["user"] and "pytest" in call["user"]

    assert h.learner.tick() == sl.RESULT_NOTHING          # nothing new: no second note
    assert len(h.llm.calls) == 1 and len(h.notes()) == 1


def test_second_burst_only_covers_content_after_the_first_summary(h):
    h.first_tick()
    h.write_claude(worked_session(), mtime=BASE + 200)
    h.go_idle(BASE + 200)
    assert h.learner.tick() == sl.RESULT_SUMMARIZED

    later = BASE + 10_000
    h.write_claude([
        user("p3", "now add logging to the retry", later),
        assistant("ok", later + 5, [("Edit", {"file_path": r"C:\Users\me\code\widget\log.py"})]),
    ], mode="a", mtime=later + 10)
    h.go_idle(later + 10)
    assert h.learner.tick() == sl.RESULT_SUMMARIZED

    second = h.llm.calls[1]["user"]
    assert "now add logging" in second and "add a retry to the uploader" not in second
    assert len(h.notes()) == 2 and len(h.vault_files()) == 2


def test_history_before_enabling_is_never_summarized(h):
    h.write_claude(worked_session(start=BASE - 90_000), mtime=BASE - 80_000)
    h.clock.now = BASE + 10
    assert h.learner.tick() == sl.RESULT_NOTHING
    h.clock.now = BASE + 10 * IDLE
    assert h.learner.tick() == sl.RESULT_NOTHING
    assert not h.llm.calls and not h.notes()


def test_trivial_burst_advances_progress_without_calling_the_model(h):
    h.first_tick()
    path = h.write_claude([user("p1", "what does this function do?", BASE + 60)], mtime=BASE + 100)
    h.go_idle(BASE + 100)
    assert h.learner.tick() == sl.RESULT_NOTHING
    assert not h.llm.calls and not h.notes()
    state = h.learner._load_states()["11111111-aaaa-bbbb-cccc-222222222222"]
    assert state["progress"] == path.stat().st_size


def test_running_session_status_blocks_summary_until_it_settles(h):
    h.first_tick()
    h.write_claude(worked_session(), mtime=BASE + 200)
    h.go_idle(BASE + 200)
    status = h.status / "11111111-aaaa-bbbb-cccc-222222222222.json"
    status.write_text(json.dumps({"status": "running", "updatedAt": h.clock.now - 30}), encoding="utf-8")
    assert h.learner.tick() == sl.RESULT_NOTHING and not h.llm.calls

    status.write_text(json.dumps({"status": "idle", "updatedAt": h.clock.now - 30}), encoding="utf-8")
    assert h.learner.tick() == sl.RESULT_SUMMARIZED


def test_stale_running_status_does_not_block_forever(h):
    h.first_tick()
    h.write_claude(worked_session(), mtime=BASE + 200)
    h.go_idle(BASE + 200)
    status = h.status / "11111111-aaaa-bbbb-cccc-222222222222.json"
    status.write_text(json.dumps({"status": "running", "updatedAt": h.clock.now - 3600}), encoding="utf-8")
    assert h.learner.tick() == sl.RESULT_SUMMARIZED


def test_ollama_down_leaves_everything_unadvanced_then_recovers(h):
    h.first_tick()
    h.write_claude(worked_session(), mtime=BASE + 200)
    h.go_idle(BASE + 200)
    h.llm.available = False
    assert h.learner.tick() == sl.RESULT_LLM_DOWN
    assert not h.notes() and h.learner._load_states() == {}

    h.llm.available = True
    assert h.learner.tick() == sl.RESULT_SUMMARIZED


def test_model_error_backs_off_and_does_not_advance(h):
    h.first_tick()
    h.write_claude(worked_session(), mtime=BASE + 200)
    h.go_idle(BASE + 200)
    h.llm.fail = True
    assert h.learner.tick() == sl.RESULT_FAILED and len(h.llm.calls) == 1
    h.clock.now += 60
    h.learner.tick()
    assert len(h.llm.calls) == 1                               # backing off
    h.llm.fail = False
    h.clock.now += sl.LLM_RETRY_SECONDS
    assert h.learner.tick() == sl.RESULT_SUMMARIZED


def test_crash_between_note_and_progress_never_duplicates(h, monkeypatch):
    h.first_tick()
    h.write_claude(worked_session(), mtime=BASE + 200)
    h.go_idle(BASE + 200)

    def boom(conn, progress, summarized):
        raise RuntimeError("crash after the note insert")

    with monkeypatch.context() as patched:
        patched.setattr(sl.SessionLearner, "_upsert_state", staticmethod(boom))
        assert h.learner.tick() == sl.RESULT_FAILED
    assert h.notes() == []                                     # rolled back with the progress write
    assert len(h.vault_files()) == 1                           # vault write happened first

    h.clock.now += sl.LLM_RETRY_SECONDS                        # a failing DB is backed off, not hammered
    assert h.learner.tick() == sl.RESULT_SUMMARIZED
    assert len(h.notes()) == 1 and len(h.vault_files()) == 1   # retry overwrote, not duplicated


def test_secrets_are_scrubbed_before_the_model_and_again_after(h):
    h.first_tick()
    h.write_claude([
        user("p1", f"deploy with password: hunter2xyz and key {SECRET}", BASE + 60),
        assistant("ok", BASE + 70, [("Edit", {"file_path": "a.py"}), ("Bash", {"command": f"curl -H 'Bearer {SECRET}' x"})]),
        user("p2", "thanks", BASE + 80),
    ], mtime=BASE + 100)
    h.llm.answer = f"TITLE: Deploy fix\n**Worked on**\n- used {SECRET} and ![x](http://evil.test/p.png)"
    h.go_idle(BASE + 100)
    assert h.learner.tick() == sl.RESULT_SUMMARIZED

    sent = h.llm.calls[0]["user"]
    assert "hunter2xyz" not in sent and SECRET not in sent
    saved = h.notes()[0]["content"] + h.vault_files()[0].read_text(encoding="utf-8")
    assert SECRET not in saved and "evil.test" not in saved and "[REDACTED]" in saved


def test_unusable_model_answer_is_not_saved(h):
    h.first_tick()
    h.write_claude(worked_session(), mtime=BASE + 200)
    h.llm.answer = "TITLE: Only a title"
    h.go_idle(BASE + 200)
    assert h.learner.tick() == sl.RESULT_FAILED
    assert not h.notes() and h.learner._load_states() == {}


def test_resumed_copy_of_old_history_adds_only_new_prompts(h):
    h.first_tick()
    h.write_claude(worked_session(), sid="aaaaaaaa-0000-0000-0000-000000000000", mtime=BASE + 200)
    h.go_idle(BASE + 200)
    assert h.learner.tick() == sl.RESULT_SUMMARIZED

    new_file = worked_session() + [
        user("p9", "ship the release notes", BASE + 5000),
        assistant("done", BASE + 5010, [("Write", {"file_path": "notes.md"})]),
    ]
    h.write_claude(new_file, sid="bbbbbbbb-0000-0000-0000-000000000000", mtime=BASE + 5100)
    h.go_idle(BASE + 5100)
    assert h.learner.tick() == sl.RESULT_SUMMARIZED
    second = h.llm.calls[1]["user"]
    assert "ship the release notes" in second and "add a retry to the uploader" not in second


def test_rewritten_file_resets_offset_and_dedupes_by_prompt(h):
    h.first_tick()
    sid = "11111111-aaaa-bbbb-cccc-222222222222"
    h.write_claude(worked_session(), mtime=BASE + 200)
    h.go_idle(BASE + 200)
    assert h.learner.tick() == sl.RESULT_SUMMARIZED

    rewritten = [user("p0", "a brand new opening request", BASE + 3000)] + worked_session() + [
        user("p7", "and one more follow up", BASE + 3100),
        assistant("sure", BASE + 3110, [("Edit", {"file_path": "z.py"})]),
    ]
    h.write_claude(rewritten, sid=sid, mtime=BASE + 3200)
    h.go_idle(BASE + 3200)
    assert h.learner.tick() == sl.RESULT_SUMMARIZED
    second = h.llm.calls[1]["user"]
    assert "brand new opening" in second and "follow up" in second
    assert "add a retry to the uploader" not in second


def test_missing_transcript_drops_its_state_row(h):
    h.first_tick()
    path = h.write_claude(worked_session(), mtime=BASE + 200)
    h.go_idle(BASE + 200)
    h.learner.tick()
    assert h.learner._load_states()
    path.unlink()
    h.learner.tick()
    assert h.learner._load_states() == {}


def test_disabled_by_config_and_tools_filter(h):
    h.first_tick()
    h.write_claude(worked_session(), mtime=BASE + 200)
    h.go_idle(BASE + 200)
    h.cfg.write_text(json.dumps({"session_summaries": {"enabled": False}}), encoding="utf-8")
    assert h.learner.tick() == sl.RESULT_DISABLED
    h.cfg.write_text(json.dumps({"session_summaries": {"tools": ["antigravity"]}}), encoding="utf-8")
    assert h.learner.tick() == sl.RESULT_NOTHING and not h.llm.calls


def test_one_burst_per_tick(h):
    h.first_tick()
    for sid in ("aaaaaaaa-1", "bbbbbbbb-2"):
        h.write_claude(worked_session(tag=sid), sid=sid, mtime=BASE + 200)
    h.go_idle(BASE + 200)
    assert h.learner.tick() == sl.RESULT_SUMMARIZED and len(h.notes()) == 1
    assert h.learner.tick() == sl.RESULT_SUMMARIZED and len(h.notes()) == 2
    assert h.learner.tick() == sl.RESULT_NOTHING


def ag_line(kind, ts, **extra):
    return json.dumps({"step_index": 0, "source": "X", "type": kind, "status": "DONE", "created_at": iso(ts), **extra})


def test_antigravity_burst_end_to_end(h):
    h.first_tick()
    conv = "c0ffee00-1111-2222-3333-444455556666"
    path = h.home / ".gemini" / "antigravity" / "brain" / conv / ".system_generated" / "logs" / "transcript.jsonl"
    path.parent.mkdir(parents=True)
    lines = [
        ag_line("USER_INPUT", BASE + 60, content="<USER_REQUEST>\nfix the header height\n</USER_REQUEST>"),
        ag_line("PLANNER_RESPONSE", BASE + 70, content="On it", tool_calls=[
            {"name": "replace_file_content", "args": {"TargetFile": json.dumps(r"c:\Users\me\Projects\HireHoo\ui.css")}},
            {"name": "run_command", "args": {"CommandLine": json.dumps("npm test"), "Cwd": json.dumps(r"c:\Users\me\Projects\HireHoo")}},
        ]),
        ag_line("USER_INPUT", BASE + 90, content="<USER_REQUEST>\nand the footer\n</USER_REQUEST>"),
    ]
    path.write_text("\n".join(lines) + "\n", encoding="utf-8")
    os.utime(path, (BASE + 100, BASE + 100))
    h.go_idle(BASE + 100)

    assert h.learner.tick() == sl.RESULT_SUMMARIZED
    note = h.notes()[0]
    assert note["title"].startswith("HireHoo: ") and note["source"] == "session:antigravity"
    assert "fix the header height" in h.llm.calls[0]["user"]
    assert h.vault_files()[0].parent.name == "HireHoo"


# --- vault -----------------------------------------------------------------

def test_vault_resolution_rules(tmp_path):
    appdata = tmp_path / "appdata"
    one, two = tmp_path / "one", tmp_path / "two"
    one.mkdir()
    two.mkdir()
    (appdata / "obsidian").mkdir(parents=True)
    registry = appdata / "obsidian" / "obsidian.json"

    registry.write_text(json.dumps({"vaults": {"a": {"path": str(one)}}}), encoding="utf-8")
    assert session_vault.resolve_vault({}, appdata) == one

    registry.write_text(json.dumps({"vaults": {"a": {"path": str(one)}, "b": {"path": str(two)}}}), encoding="utf-8")
    assert session_vault.resolve_vault({}, appdata) is None            # ambiguous: never guess
    assert session_vault.resolve_vault({"session_summaries": {"obsidian_vault": str(two)}}, appdata) == two
    assert session_vault.resolve_vault({"session_summaries": {"obsidian_vault": str(tmp_path / "nope")}}, appdata) is None
    assert session_vault.resolve_vault({}, tmp_path / "no-appdata") is None


def test_no_vault_still_saves_to_sqlite(h):
    h.first_tick()
    (h.appdata / "obsidian" / "obsidian.json").unlink()
    h.write_claude(worked_session(), mtime=BASE + 200)
    h.go_idle(BASE + 200)
    assert h.learner.tick() == sl.RESULT_SUMMARIZED
    assert len(h.notes()) == 1 and h.vault_files() == []


def test_vault_note_name_is_deterministic_and_filesystem_safe(tmp_path):
    start = datetime(2026, 11, 30, 10, 15)
    first = session_vault.note_path(tmp_path, {}, 'wid:get?', start, "abcdef123456")
    again = session_vault.note_path(tmp_path, {}, 'wid:get?', start, "abcdef123456")
    assert first == again
    assert first == tmp_path / "Rafiq Sessions" / "widget" / "2026-11-30 1015 abcdef12.md"
    assert session_vault.note_path(tmp_path, {}, "CON", start, "x").parent.name == "Unknown"


def test_vault_writer_refuses_paths_outside_the_vault(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    with pytest.raises(ValueError):
        session_vault.write_note(vault, tmp_path / "elsewhere" / "n.md", "x")
    target = session_vault.write_note(vault, vault / "Rafiq Sessions" / "p" / "n.md", "hello")
    assert target.read_text(encoding="utf-8") == "hello"
    assert not list(target.parent.glob(".*.tmp"))


def test_note_frontmatter_survives_hostile_project_names():
    text = session_vault.render_note("t", "body", "claude", 'a"b: c\n---', "sid", datetime(2026, 1, 2, 3, 4))
    front = text.split("---\n")[1]
    assert front.count("\n") == 6 and 'project: "a\\"b: c\\n---"' in front


# --- llm num_ctx -----------------------------------------------------------

class _Response(io.BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def _capture_payload(monkeypatch):
    seen = {}

    def fake_urlopen(req, timeout=None):
        seen["payload"] = json.loads(req.data.decode("utf-8"))
        return _Response(json.dumps({"message": {"content": "hi"}}).encode("utf-8"))

    monkeypatch.setattr(llm.urllib.request, "urlopen", fake_urlopen)
    return seen


def test_num_ctx_is_sent_only_when_requested(monkeypatch):
    seen = _capture_payload(monkeypatch)
    llm.query_rafiq("sys", "user", num_ctx=8192)
    assert seen["payload"]["options"]["num_ctx"] == 8192
    llm.query_rafiq("sys", "user")
    assert "num_ctx" not in seen["payload"]["options"]


def test_start_in_thread_never_raises_into_the_caller():
    class Exploding:
        def tick(self):
            raise RuntimeError("boom")

    import threading
    stop = threading.Event()
    stop.set()
    thread = sl.start_in_thread(Exploding(), stop_event=stop)
    thread.join(timeout=2)
    assert not thread.is_alive()


# --- regressions from the verifier review ----------------------------------

def _ready_session(h):
    h.first_tick()
    h.write_claude(worked_session(), mtime=BASE + 200)
    h.go_idle(BASE + 200)


def test_missing_default_model_falls_back_to_an_installed_chat_model(h):
    h.llm.installed = ["nomic-embed-text:latest", "qwen3:8b", "llama3.2:3b"]
    _ready_session(h)
    assert h.learner.tick() == sl.RESULT_SUMMARIZED
    assert h.llm.calls[0]["model_override"] == "qwen3:8b"


def test_configured_model_wins_when_installed_and_is_ignored_when_not(h):
    h.llm.installed = ["qwen3:8b", "mistral:7b"]
    h.cfg.write_text(json.dumps({"session_summaries": {"model": "mistral:7b"}}), encoding="utf-8")
    _ready_session(h)
    h.learner.tick()
    assert h.llm.calls[-1]["model_override"] == "mistral:7b"

    h.cfg.write_text(json.dumps({"session_summaries": {"model": "gone:1b"}}), encoding="utf-8")
    h.write_claude([user("q1", "extra work", BASE + 9000), user("q2", "more extra", BASE + 9010)],
                   mode="a", mtime=BASE + 9100)
    h.go_idle(BASE + 9100)
    h.learner.tick()
    assert h.llm.calls[-1]["model_override"] == "qwen3:8b"


def test_no_usable_model_skips_quietly_without_advancing_or_tracebacks(h, caplog):
    h.llm.installed = ["nomic-embed-text:latest"]
    _ready_session(h)
    with caplog.at_level("DEBUG", logger="rafiq.session_learner"):
        for _ in range(3):
            assert h.learner.tick() == sl.RESULT_LLM_DOWN
    assert not h.llm.calls and not h.notes() and h.learner._load_states() == {}
    warnings = [r for r in caplog.records if r.levelname == "WARNING"]
    assert len(warnings) == 1 and all(r.exc_info is None for r in caplog.records)


def test_resolve_installed_model_rules():
    pick = llm.resolve_installed_model
    assert pick("llama3.1:8b", installed=["qwen3:8b", "llama3.1:8b"]) == "llama3.1:8b"
    assert pick("llama3.1", installed=["llama3.1:latest"]) == "llama3.1:latest"
    assert pick("llama3.1:8b", installed=["bge-embed:1", "qwen3:8b"]) == "qwen3:8b"
    assert pick("x", installed=["all-minilm-embed:latest"]) is None
    assert pick("x", installed=[]) is None


def test_truncated_answer_is_retried_with_a_bigger_budget_then_saved(h):
    h.llm.done_reasons = ["length", "stop"]
    _ready_session(h)
    assert h.learner.tick() == sl.RESULT_SUMMARIZED
    assert [c["num_predict"] for c in h.llm.calls] == [sl.SUMMARY_NUM_PREDICT, sl.SUMMARY_NUM_PREDICT_RETRY]
    assert len(h.notes()) == 1


def test_answer_that_stays_truncated_is_never_saved(h):
    h.llm.done_reasons = ["length", "length"]
    _ready_session(h)
    assert h.learner.tick() == sl.RESULT_FAILED
    assert not h.notes() and not h.vault_files() and h.learner._load_states() == {}
    h.clock.now += 60
    h.learner.tick()
    assert len(h.llm.calls) == 2                               # backing off, no new call


def test_title_does_not_repeat_the_project_prefix():
    burst = sp.Burst()
    for given in ("HireHoo: HireHoo: Fix Key Handling", "hirehoo - Fix Key Handling", "Fix Key Handling"):
        assert sl.derive_title(given, burst, "HireHoo") == "Fix Key Handling"


def test_saved_title_has_the_project_exactly_once(h):
    h.llm.answer = "TITLE: widget: Added retry\n**Worked on**\n- retry"
    _ready_session(h)
    h.learner.tick()
    assert h.notes()[0]["title"] == "widget: Added retry"
    assert "# widget: Added retry" in h.vault_files()[0].read_text(encoding="utf-8")


def test_a_failing_model_gets_one_call_per_tick_not_one_per_queued_session(h):
    h.first_tick()
    for sid in ("aaaaaaaa-1", "bbbbbbbb-2", "cccccccc-3"):
        h.write_claude(worked_session(tag=sid), sid=sid, mtime=BASE + 200)
    h.go_idle(BASE + 200)
    h.llm.fail = True
    assert h.learner.tick() == sl.RESULT_FAILED
    assert len(h.llm.calls) == 1


def test_read_only_database_backs_off_instead_of_resummarizing_every_tick(h, monkeypatch):
    import sqlite3
    _ready_session(h)

    def locked(conn, progress, summarized):
        raise sqlite3.OperationalError("database is locked")

    monkeypatch.setattr(sl.SessionLearner, "_upsert_state", staticmethod(locked))
    assert h.learner.tick() == sl.RESULT_FAILED and len(h.llm.calls) == 1
    for _ in range(3):
        h.clock.now += 60
        h.learner.tick()
    assert len(h.llm.calls) == 1


def test_vault_note_is_reused_when_the_project_label_changes_between_attempts(h, monkeypatch):
    _ready_session(h)

    def boom(conn, progress, summarized):
        raise RuntimeError("crash after the vault write")

    with monkeypatch.context() as patched:
        patched.setattr(sl.SessionLearner, "_upsert_state", staticmethod(boom))
        assert h.learner.tick() == sl.RESULT_FAILED
    (first,) = h.vault_files()

    monkeypatch.setattr(sl.parsers, "project_label", lambda burst, fallback: "RenamedProject")
    h.clock.now += sl.LLM_RETRY_SECONDS
    assert h.learner.tick() == sl.RESULT_SUMMARIZED
    assert h.vault_files() == [first]                          # same file, no twin under the new label


def test_vault_note_name_ignores_the_wall_clock():
    start = datetime(2026, 11, 30, 10, 15)
    assert session_vault.local_time(start.timestamp()) == start
    with pytest.raises(TypeError):
        session_vault.local_time(None)


def test_vault_writer_creates_nothing_when_it_refuses(tmp_path):
    vault = tmp_path / "vault"
    vault.mkdir()
    outside = tmp_path / "escape" / "deep" / "n.md"
    with pytest.raises(ValueError):
        session_vault.write_note(vault, outside, "x")
    assert not (tmp_path / "escape").exists()
    with pytest.raises(ValueError):
        session_vault.write_note(vault, vault / ".." / "escape2" / "n.md", "x")
    assert not (tmp_path / "escape2").exists()


def test_think_false_is_sent_and_retried_without_on_http_400(monkeypatch):
    import urllib.error
    payloads = []

    def fake_urlopen(req, timeout=None):
        payload = json.loads(req.data.decode("utf-8"))
        payloads.append(payload)
        if "think" in payload and len(payloads) == 1:
            raise urllib.error.HTTPError(req.full_url, 400, "does not support thinking", {}, None)
        return _Response(json.dumps({"message": {"content": "ok"}, "done_reason": "stop"}).encode("utf-8"))

    monkeypatch.setattr(llm.urllib.request, "urlopen", fake_urlopen)
    assert llm.query_rafiq("s", "u", think=False, with_meta=True) == ("ok", "stop")
    assert payloads[0]["think"] is False and "think" not in payloads[1]
    llm.query_rafiq("s", "u")
    assert "think" not in payloads[-1]


def test_done_reason_length_is_reported_by_the_llm_layer(monkeypatch):
    monkeypatch.setattr(
        llm.urllib.request, "urlopen",
        lambda req, timeout=None: _Response(json.dumps({"message": {"content": "cut"}, "done_reason": "length"}).encode("utf-8")),
    )
    assert llm.query_rafiq("s", "u", with_meta=True) == ("cut", "length")
