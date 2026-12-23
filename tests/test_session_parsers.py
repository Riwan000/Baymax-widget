import json

from companion import session_parsers as sp

T0 = 1_000_000_000.0  # enabled_at used by most tests (an early epoch)


def iso(offset_seconds=0):
    from datetime import datetime, timezone
    return datetime.fromtimestamp(T0 + 100 + offset_seconds, timezone.utc).isoformat().replace("+00:00", "Z")


def claude_user(uuid, text, ts=None, **extra):
    entry = {"type": "user", "uuid": uuid, "timestamp": ts or iso(), "cwd": r"C:\Users\me\code\widget",
             "message": {"role": "user", "content": text}}
    entry.update(extra)
    return json.dumps(entry)


def claude_assistant(text="", tools=(), ts=None):
    blocks = ([{"type": "text", "text": text}] if text else []) + [
        {"type": "tool_use", "name": name, "input": args} for name, args in tools
    ]
    return json.dumps({"type": "assistant", "uuid": "a-" + text[:5], "timestamp": ts or iso(),
                       "cwd": r"C:\Users\me\code\widget", "message": {"role": "assistant", "content": blocks}})


# --- Claude ---------------------------------------------------------------

def test_claude_collects_prompts_files_commands_and_project():
    lines = [
        claude_user("u1", "add a retry to the uploader"),
        claude_assistant("Adding retry", [("Edit", {"file_path": r"C:\Users\me\code\widget\upload.py"}),
                                         ("Bash", {"command": "cd x && API_KEY=zzz pytest -q"})]),
        claude_user("u2", "now make it configurable"),
        claude_assistant("Done", [("Write", {"file_path": "C:/Users/me/code/widget/cfg.py"}),
                                  ("NotebookEdit", {"notebook_path": "n.ipynb"})]),
    ]
    burst = sp.parse_claude_lines(lines, T0)
    assert [t for _, t in burst.prompts] == ["add a retry to the uploader", "now make it configurable"]
    assert burst.files == [r"C:\Users\me\code\widget\upload.py", "C:/Users/me/code/widget/cfg.py", "n.ipynb"]
    assert burst.commands == ["pytest"]
    assert sp.project_label(burst, "fallback") == "widget"
    assert not sp.is_trivial(burst)


def test_claude_skips_compact_boundary_summary_meta_sidechain_and_noise():
    lines = [
        json.dumps({"type": "system", "subtype": "compact_boundary", "timestamp": iso()}),
        claude_user("c1", "This session is being continued from a previous conversation...", isCompactSummary=True),
        claude_user("c2", "This session is being continued from a previous conversation that ran out"),
        claude_user("m1", "meta text", isMeta=True),
        claude_user("s1", "sidechain text", isSidechain=True),
        claude_user("n1", "<command-name>/compact</command-name>"),
        claude_user("n2", "<local-command-stdout>ok</local-command-stdout>"),
        claude_user("n3", "<system-reminder>only a reminder</system-reminder>"),
        claude_user("n4", "<task-notification>x</task-notification>"),
        claude_user("real", "fix the bug <system-reminder>noise</system-reminder>"),
        json.dumps({"type": "user", "uuid": "tr", "timestamp": iso(), "message": {"content": [
            {"type": "tool_result", "tool_use_id": "t", "content": "file contents here"}]}}),
    ]
    burst = sp.parse_claude_lines(lines, T0)
    assert [t for _, t in burst.prompts] == ["fix the bug"]


def test_claude_ignores_entries_older_than_enabled_at():
    old = claude_user("o", "ancient request", ts="2001-01-01T00:00:00Z")
    new = claude_user("n", "fresh request")
    burst = sp.parse_claude_lines([old, new], T0)
    assert [t for _, t in burst.prompts] == ["fresh request"]


def test_claude_resume_replay_is_dropped_with_its_assistant_work():
    seen = {"u-old"}
    lines = [
        claude_user("u-old", "old request already summarized"),
        claude_assistant("old answer", [("Edit", {"file_path": "old.py"})]),
        claude_user("u-new", "brand new request"),
        claude_assistant("new answer", [("Edit", {"file_path": "new.py"})]),
    ]
    burst = sp.parse_claude_lines(lines, T0, is_seen=lambda key: key in seen)
    assert [t for _, t in burst.prompts] == ["brand new request"]
    assert burst.files == ["new.py"]
    assert burst.assistant == ["new answer"]


def test_claude_all_seen_means_nothing_new():
    lines = [claude_user("u1", "x"), claude_assistant("a", [("Edit", {"file_path": "f.py"})])]
    burst = sp.parse_claude_lines(lines, T0, is_seen=lambda key: True)
    assert not sp.has_content(burst)


def test_claude_bad_lines_are_skipped():
    burst = sp.parse_claude_lines(["{not json", "", "[]", claude_user("u1", "ok one")], T0)
    assert len(burst.prompts) == 1


def test_trivial_filter():
    one_prompt = sp.parse_claude_lines([claude_user("u1", "what does this do?")], T0)
    assert sp.is_trivial(one_prompt)
    with_edit = sp.parse_claude_lines(
        [claude_user("u1", "fix it"), claude_assistant("", [("Edit", {"file_path": "a.py"})])], T0)
    assert not sp.is_trivial(with_edit)
    two_prompts = sp.parse_claude_lines([claude_user("u1", "a b"), claude_user("u2", "c d")], T0)
    assert not sp.is_trivial(two_prompts)


# --- Antigravity ----------------------------------------------------------

def ag_user(text, created=None):
    return json.dumps({"step_index": 0, "source": "USER_EXPLICIT", "type": "USER_INPUT", "status": "DONE",
                       "created_at": created or iso(),
                       "content": f"<USER_REQUEST>\n{text}\n</USER_REQUEST>\n<ADDITIONAL_METADATA>\nlocal time\n</ADDITIONAL_METADATA>"})


def ag_planner(content="", calls=(), created=None, step=1):
    entry = {"step_index": step, "source": "MODEL", "type": "PLANNER_RESPONSE", "status": "DONE",
             "created_at": created or iso(),
             "tool_calls": [{"name": n, "args": {k: json.dumps(v) for k, v in a.items()}} for n, a in calls]}
    if content:
        entry["content"] = content
    return json.dumps(entry)


def test_antigravity_extracts_request_edits_commands_and_project():
    lines = [
        ag_user("make the buttons the same height"),
        ag_planner("Looking at the CSS", [
            ("replace_file_content", {"TargetFile": r"c:\Users\me\Projects\HireHoo\ui.css"}),
            ("write_file", {"Path": "c:/Users/me/Projects/HireHoo/a.py"}),
            ("run_command", {"CommandLine": "npm run build --token abc", "Cwd": r"c:\Users\me\Projects\HireHoo"}),
            ("view_file", {"AbsolutePath": "c:/other.py"}),
        ]),
        json.dumps({"type": "GENERIC", "created_at": iso(), "content": "tool output"}),
        json.dumps({"type": "SYSTEM_MESSAGE", "created_at": iso(), "content": "sys"}),
    ]
    burst = sp.parse_antigravity_lines(lines, T0)
    assert [t for _, t in burst.prompts] == ["make the buttons the same height"]
    assert burst.files == [r"c:\Users\me\Projects\HireHoo\ui.css", "c:/Users/me/Projects/HireHoo/a.py"]
    assert burst.commands == ["npm"]
    assert burst.assistant == ["Looking at the CSS"]
    assert sp.project_label(burst, "Antigravity") == "HireHoo"


def test_antigravity_project_falls_back_to_file_folder_then_label():
    only_edit = sp.parse_antigravity_lines(
        [ag_planner("", [("write_to_file", {"TargetFile": "c:/work/proj/a.py"})])], T0)
    assert sp.project_label(only_edit, "Antigravity") == "proj"
    empty = sp.parse_antigravity_lines([ag_user("hello there")], T0)
    assert sp.project_label(empty, "Antigravity") == "Antigravity"


def test_antigravity_step_index_resets_do_not_matter_prompts_dedupe_by_content_hash():
    first = [ag_user("do the thing", created="2026-11-30T10:00:00Z"), ag_planner(step=1)]
    rewound = [ag_planner(step=0), ag_user("do the thing", created="2026-11-30T10:00:00Z"), ag_user("another", created="2026-11-30T10:05:00Z")]
    burst1 = sp.parse_antigravity_lines(first, 0)
    seen = set(burst1.prompt_keys)
    assert len(seen) == 1
    burst2 = sp.parse_antigravity_lines(rewound, 0, is_seen=lambda key: key in seen)
    assert [t for _, t in burst2.prompts] == ["another"]


def test_antigravity_respects_enabled_at():
    lines = [ag_user("old", created="2020-01-01T00:00:00Z"), ag_user("new", created="2026-11-30T10:00:00Z")]
    cutoff = 1_700_000_000.0
    burst = sp.parse_antigravity_lines(lines, cutoff)
    assert [t for _, t in burst.prompts] == ["new"]


# --- incremental reading --------------------------------------------------

def test_read_new_lines_stops_at_last_complete_line(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_bytes(b'{"a":1}\n{"b":2}\n{"c":')
    lines, offset = sp.read_new_lines(path, 0)
    assert lines == ['{"a":1}', '{"b":2}']
    assert offset == len(b'{"a":1}\n{"b":2}\n')
    with open(path, "ab") as handle:
        handle.write(b"3}\n")
    lines, offset2 = sp.read_new_lines(path, offset)
    assert lines == ['{"c":3}'] and offset2 == path.stat().st_size


def test_read_new_lines_tolerates_bad_bytes_and_no_growth(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_bytes(b'ok\xff\xfe\n')
    lines, offset = sp.read_new_lines(path, 0)
    assert len(lines) == 1 and "ok" in lines[0]
    assert sp.read_new_lines(path, offset) == ([], offset)


def test_read_new_lines_keeps_head_and_tail_of_a_huge_backlog(tmp_path):
    path = tmp_path / "t.jsonl"
    rows = [f"line-{i:05d}".encode() for i in range(2000)]
    path.write_bytes(b"\n".join(rows) + b"\n")
    lines, offset = sp.read_new_lines(path, 0, max_bytes=2000)
    assert lines[0] == "line-00000" and lines[-1] == "line-01999"
    assert len(lines) < 2000
    assert all(line.startswith("line-") and len(line) == 10 for line in lines)
    assert offset == path.stat().st_size


def test_fingerprint_survives_growth_but_not_replacement(tmp_path):
    path = tmp_path / "t.jsonl"
    path.write_bytes(b"short start\n")
    stored = sp.fingerprint(path)
    with open(path, "ab") as handle:
        handle.write(b"more\n" * 2000)
    assert sp.fingerprint_matches(path, stored)
    path.write_bytes(b"completely different\n")
    assert not sp.fingerprint_matches(path, stored)
    assert sp.fingerprint_matches(path, "")


# --- digest ---------------------------------------------------------------

def test_digest_has_names_only_and_is_capped_head_and_tail():
    lines = [claude_user(f"u{i}", f"request number {i} " + "x" * 200) for i in range(60)]
    lines.append(claude_assistant("final outcome note", [("Bash", {"command": "git push --token SECRETVALUE"})]))
    burst = sp.parse_claude_lines(lines, T0)
    digest = sp.build_digest(burst, "claude", "widget")
    assert len(digest) <= sp.DIGEST_MAX_CHARS + 40
    assert "request number 0" in digest and "final outcome note" in digest
    assert "middle omitted" in digest
    assert "SECRETVALUE" not in digest and "--token" not in digest


def test_digest_lists_short_paths_not_full_paths():
    burst = sp.parse_claude_lines(
        [claude_user("u1", "go"), claude_assistant("", [("Edit", {"file_path": r"C:\Users\me\code\widget\upload.py"})])], T0)
    digest = sp.build_digest(burst, "claude", "widget")
    assert "widget/upload.py" in digest and "Users" not in digest


# --- regressions from the verifier review ----------------------------------

def _edit_burst(*paths, cwds=()):
    lines = [ag_user("work on it"), ag_planner("", [("write_to_file", {"TargetFile": p}) for p in paths])]
    lines += [ag_planner("", [("run_command", {"CommandLine": "ls", "Cwd": c})]) for c in cwds]
    return sp.parse_antigravity_lines(lines, T0)


def test_project_label_walks_up_to_the_repo_root_on_disk(tmp_path):
    repo = tmp_path / "Loadly"
    (repo / ".git").mkdir(parents=True)
    (repo / "src" / "components" / "ui").mkdir(parents=True)
    burst = _edit_burst(str(repo / "src" / "components" / "ui" / "x.tsx"), str(repo / "src" / "a.ts"))
    assert sp.project_label(burst, "Antigravity") == "Loadly"


def test_project_label_uses_other_project_markers_and_cwd_subfolders(tmp_path):
    app = tmp_path / "shop"
    (app / "frontend").mkdir(parents=True)
    (app / "package.json").write_text("{}", encoding="utf-8")
    burst = _edit_burst(cwds=[str(app / "frontend")])
    assert sp.project_label(burst, "Antigravity") == "shop"


def test_project_label_strips_generic_folders_when_nothing_exists_on_disk():
    burst = _edit_burst("c:/Users/me/Projects/Loadly/src/components/x.tsx", "c:/Users/me/Projects/Loadly/src/lib/y.ts")
    assert sp.project_label(burst, "Antigravity") == "Loadly"
    nested = _edit_burst("c:/work/Loadly/src/components/ui/x.tsx")
    assert sp.project_label(nested, "Antigravity") == "Loadly"
    cwd_sub = _edit_burst(cwds=[r"c:\work\Loadly\frontend", r"c:\work\Loadly\frontend", r"c:\work\Loadly"])
    assert sp.project_label(cwd_sub, "Antigravity") == "Loadly"


def test_project_label_never_returns_a_home_folder_or_generic_name():
    assert sp.project_label(_edit_burst("c:/Users/me/notes.md"), "Antigravity") == "Antigravity"
    assert sp.project_label(_edit_burst("c:/src/x.py"), "Antigravity") == "Antigravity"


def test_entries_without_a_timestamp_cannot_bypass_the_backfill_guard():
    no_ts = json.dumps({"type": "user", "uuid": "u", "message": {"content": "undated request"}})
    assert not sp.has_content(sp.parse_claude_lines([no_ts], T0))
    ag = json.dumps({"type": "USER_INPUT", "content": "<USER_REQUEST>undated</USER_REQUEST>"})
    assert not sp.has_content(sp.parse_antigravity_lines([ag], T0))


def test_antigravity_replayed_prompts_are_counted_once():
    first = json.loads(ag_user("make the height the same", created="2026-11-15T10:46:38Z"))
    replay = dict(first, created_at="2026-11-15T11:26:41Z")
    burst = sp.parse_antigravity_lines([json.dumps(first), json.dumps(replay)], T0)
    assert [t for _, t in burst.prompts] == ["make the height the same"]
    assert sp.is_trivial(burst)
    other_step = dict(first, step_index=7, created_at="2026-11-15T12:00:00Z")
    assert len(sp.parse_antigravity_lines([json.dumps(first), json.dumps(other_step)], T0).prompts) == 2


def test_home_folder_prefixes_never_reach_the_digest():
    lines = [
        claude_user("u1", r"look at file:///c:/Users/Riwano/Desktop/app/x.py and C:\Users\Riwano\a.txt"),
        claude_assistant("see file:///c:/Users/Riwano/Desktop/app/y.py", [("Edit", {"file_path": "a.py"})]),
        claude_user("u2", "ok go"),
    ]
    digest = sp.build_digest(sp.parse_claude_lines(lines, T0), "claude", "app")
    assert "Riwano" not in digest and "~/Desktop/app/x.py" in digest


def test_antigravity_retried_turn_keeps_the_work_of_the_retry():
    # Real shape (conversation 00c63a75): step 0 abandoned at 10:46, re-logged at
    # 11:26, and only the retry's responses contain the edits.
    first = json.loads(ag_user("make the buttons the same height", created="2026-11-15T10:46:38Z"))
    retry = dict(first, created_at="2026-11-15T11:26:41Z")
    lines = [
        json.dumps(first),
        json.dumps(retry),
        ag_planner("Done", [("edit_file", {"Path": "c:/work/loadly/src/Button.tsx"})], created="2026-11-15T11:27:00Z"),
    ]
    burst = sp.parse_antigravity_lines(lines, T0, conversation_id="conv-1")
    assert [t for _, t in burst.prompts] == ["make the buttons the same height"]
    assert burst.files  # the retry's edit survived


def test_antigravity_retry_in_a_later_burst_keeps_its_work():
    # The abandoned attempt idled past idle_minutes and was summarized on its own,
    # so the retry arrives in the next incremental read with an already-seen key.
    first = json.loads(ag_user("make the buttons the same height", created="2026-11-15T10:46:38Z"))
    tick1 = sp.parse_antigravity_lines([json.dumps(first)], T0, conversation_id="conv-1")
    seen = set(tick1.prompt_keys)
    retry = dict(first, created_at="2026-11-15T11:26:41Z")
    lines = [
        json.dumps(retry),
        ag_planner("Done", [("edit_file", {"Path": "c:/work/loadly/src/Navbar.jsx"})], created="2026-11-15T11:27:00Z"),
    ]
    tick2 = sp.parse_antigravity_lines(
        lines, T0, is_seen=lambda key: key in seen, conversation_id="conv-1", rereading=False,
    )
    assert [t for _, t in tick2.prompts] == ["make the buttons the same height"]
    assert tick2.files  # the retry's edit is kept
    reread = sp.parse_antigravity_lines(
        lines, T0, is_seen=lambda key: key in seen, conversation_id="conv-1", rereading=True,
    )
    assert not reread.files  # a reset re-read still skips already-summarized work


def test_antigravity_same_prompt_in_another_conversation_is_not_seen():
    lines = [ag_user("yes"), ag_planner("ok", [("edit_file", {"Path": "c:/work/app/a.py"})])]
    first = sp.parse_antigravity_lines(lines, T0, conversation_id="conv-a")
    seen = set(first.prompt_keys)
    other = sp.parse_antigravity_lines(lines, T0, is_seen=lambda key: key in seen, conversation_id="conv-b")
    assert [t for _, t in other.prompts] == ["yes"]
    assert other.files
    same = sp.parse_antigravity_lines(lines, T0, is_seen=lambda key: key in seen, conversation_id="conv-a")
    assert same.prompts == [] and not same.files
