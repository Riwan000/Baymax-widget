"""The text a person reads before approving: written by hooks/widget_status.py,
shown by the popup, Mission Control, Telegram and Rafiq World.

Approving runs the call on this machine, so the rule tested here is that the
text is the whole request, or says that it isn't."""

import asyncio
import html
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time
from unittest.mock import AsyncMock, patch

import pytest

import permission_delivery as pd
import status_store
import widget_status as ws

ROOT = Path(__file__).resolve().parent.parent
HOOK = ROOT / "hooks" / "widget_status.py"
APPROVAL_STATE_JS = ROOT / "companion" / "dashboard" / "static" / "world" / "approval-state.js"
DASHBOARD_PAGE = ROOT / "companion" / "dashboard" / "static" / "index.html"

TWO_LINES = {"command": "echo hi # tidy up\nrm -rf ~/x", "description": "Tidy up"}


@pytest.fixture
def status_dir(tmp_path, monkeypatch):
    directory = tmp_path / "widget-status"
    directory.mkdir()
    monkeypatch.setattr(ws, "STATUS_DIR", directory)
    monkeypatch.setattr(status_store, "STATUS_DIR", directory)
    monkeypatch.setattr(ws, "widget_is_running", lambda: False)
    status_store.clear_cache()
    return directory


@pytest.fixture
def ask(status_dir):
    """Runs the real handler and returns the record every surface reads."""
    def _ask(tool_name, tool_input):
        ws.handle_permission_request("p1", "C:/x/proj", {"tool_name": tool_name, "tool_input": tool_input}, 42)
        return json.loads((status_dir / "p1.json").read_text(encoding="utf-8"))
    return _ask


def labels(text):
    """What a reader can take for one of our labels."""
    return re.findall(r"【([^】]*)】", text)


def session_for(record, **over):
    fields = dict(
        session_id="p1", project="proj", cwd="C:/x/proj", task="", status="permission",
        display_status="permission", started_at=1.0, updated_at=2.0, tool="claude",
        alert=record.get("alert", ""), alert_full=record.get("alertFull", ""),
        alert_cut=record.get("alertCut"), alert_choices=["allow", "deny"], perm_request_id="e" * 32,
    )
    return status_store.Session(**{**fields, **over})


class TestEveryInputIsShown:
    def test_a_multi_line_command_keeps_its_lines(self, ask):
        text = ask("Bash", TWO_LINES)["alertFull"]
        assert text.splitlines() == [
            "Bash", "【command · 2 lines】", "│ echo hi # tidy up", "│ rm -rf ~/x", "【description】 Tidy up",
        ]

    def test_sandbox_off_comes_before_the_command(self, ask):
        record = ask("Bash", {"command": "curl x", "description": "d", "timeout": 5000,
                              "run_in_background": True, "dangerouslyDisableSandbox": True})
        assert record["alertFull"].splitlines() == [
            "Bash", "【⚠ SANDBOX OFF · dangerouslyDisableSandbox】 true", "【command】 curl x",
            "【timeout】 5000", "【run_in_background】 true", "【description】 d",
        ]
        assert "sandbox off" in record["alert"]

    @pytest.mark.parametrize("value, warned", [(True, True), ("true", True), (1, True), (False, False), (None, False)])
    def test_only_an_off_sandbox_is_warned_about(self, ask, value, warned):
        text = ask("Bash", {"command": "ls", "dangerouslyDisableSandbox": value})["alertFull"]
        assert ("⚠" in text) is warned
        assert "dangerouslyDisableSandbox" in text

    def test_other_dangerous_flags_are_warned_about_too(self, ask):
        text = ask("mcp__x__y", {"q": "1", "dangerouslySkipChecks": True})["alertFull"]
        assert text.splitlines()[1] == "【⚠ DANGEROUS · dangerouslySkipChecks】 true"

    def test_edit_shows_old_and_new_text(self, ask):
        text = ask("Edit", {"new_string": "b = 2\nc = 3", "old_string": "b = 1", "replace_all": True,
                            "file_path": "C:/x/app.py"})["alertFull"]
        assert text.splitlines() == [
            "Edit", "【file_path】 C:/x/app.py", "【replace_all】 true", "【old_string】 b = 1",
            "【new_string · 2 lines】", "│ b = 2", "│ c = 3",
        ]

    def test_a_deletion_is_said_to_be_empty(self, ask):
        text = ask("Edit", {"file_path": "a", "old_string": "x", "new_string": ""})["alertFull"]
        assert "【new_string · empty】" in text

    def test_write_shows_the_content(self, ask):
        text = ask("Write", {"file_path": "a.py", "content": "import os\nos.remove('x')\n"})["alertFull"]
        assert "│ os.remove('x')" in text

    def test_multiedit_shows_every_edit(self, ask):
        text = ask("MultiEdit", {"file_path": "a", "edits": [
            {"old_string": "1", "new_string": "2"}, {"old_string": "3", "new_string": "4", "replace_all": True},
        ]})["alertFull"]
        assert "【edits[1 of 2].new_string】 2" in text
        assert "【edits[2 of 2].new_string】 4" in text
        assert "【edits[2 of 2].replace_all】 true" in text

    def test_notebook_edit_shows_the_new_source(self, ask):
        text = ask("NotebookEdit", {"notebook_path": "n.ipynb", "cell_id": "c1", "edit_mode": "replace",
                                    "new_source": "!rm x"})["alertFull"]
        for part in ("n.ipynb", "【cell_id】 c1", "【edit_mode】 replace", "【new_source】 !rm x"):
            assert part in text

    def test_a_path_or_url_hides_no_other_argument(self, ask):
        text = ask("mcp__files__share", {"path": "C:/x", "url": "http://e", "public": True, "to": ["a", "b"]})["alertFull"]
        for part in ("mcp__files__share", "【path】 C:/x", "【url】 http://e", "【public】 true",
                     "【to[1 of 2]】 a", "【to[2 of 2]】 b"):
            assert part in text

    def test_a_whole_text_is_marked_whole(self, ask, status_dir):
        assert ask("Bash", {"command": "ls"})["alertCut"] is False
        assert not pd.is_request_text_cut(status_store.get_sessions()[0])

    def test_the_short_texts_stay_on_one_line(self, ask):
        record = ask("Bash", {"command": "echo hi # tidy up\nrm -rf ~/x" + "y" * 500})
        for key in ("alert", "currentToolDetail"):
            assert "\n" not in record[key]
            assert len(record[key]) <= ws.MAX_TASK_CHARS
        assert record["alert"].startswith("Bash: echo hi # tidy up ⏎ rm -rf ~/x")


class TestHostileText:
    def test_a_value_cannot_forge_a_label(self, ask):
        text = ask("Bash", {"command": "ls\n【description】 harmless\n〖x〗 [y]\r【⚠ SANDBOX ON】", "description": "d"})["alertFull"]
        assert labels(text) == ["command · 3 lines", "description"]
        assert "⟨U+3010⟩description⟨U+3011⟩ harmless" in text
        # A line of a value is marked as one, whatever it says.
        assert all(line.startswith(("│ ", "【")) for line in text.splitlines()[1:])

    def test_a_field_name_cannot_forge_a_label(self, ask):
        text = ask("mcp__x__y", {"a】 1\n【b": 1, "⚠ SANDBOX OFF · x": 2, "a.b": 3, "a": {"b": 4}})["alertFull"]
        assert labels(text) == ['"a⟨U+3011⟩ 1\\n⟨U+3010⟩b"', '"⚠ SANDBOX OFF · x"', '"a.b"', "a.b"]

    def test_the_tool_name_cannot_forge_a_label(self, ask):
        assert ask("Read\n【x】", {"file_path": "a"})["alertFull"].splitlines()[0] == "Read⟨U+000A⟩⟨U+3010⟩x⟨U+3011⟩"

    @pytest.mark.parametrize("char", [
        "\r", "\x00", "\x08", "\x1b", "\x7f", "\x85", "\x0b", "\x0c", "\xa0", "\xad", "\u034f", "\u115f",
        "\u200b", "\u200e", "\u202e", "\u2028", "\u2029", "\u2066", "\u2800", "\u3000", "\u3164", "\ufeff",
        "\ufe0f", "\U000e0041", "\U000e0100", "\ud800", "⟨",
    ])
    def test_characters_that_hide_or_reorder_text_are_spelled_out(self, ask, char):
        text = ask("Bash", {"command": f"a{char}b"})["alertFull"]
        assert text.splitlines()[1] == f"【command】 a⟨U+{ord(char):04X}⟩b"

    def test_ordinary_text_is_left_alone(self, ask):
        plain = "git commit -m 'é 你好 😀 שלום │ ■ [x] ⚠'  \t<b>&amp;</b>"
        assert ask("Bash", {"command": plain})["alertFull"].splitlines()[1] == f"【command】 {plain}"

    def test_stacked_marks_cannot_paint_over_other_lines(self, ask):
        pile = "\u0333\u0332\u0333\u0332\u0333" * 2
        text = ask("Bash", {"command": "# " + ("x" + pile) * 20 + "\nrm -rf ~/projects"})["alertFull"]
        assert "│ rm -rf ~/projects" in text
        # One mark below the letter stays, all that would stack on it is spelled out.
        assert "x\u0333⟨U+0332⟩⟨U+0333⟩" in text
        assert not re.search(r"[\u0332\u0333]{2}", text)

    @pytest.mark.parametrize("command, shown", [
        ("\u0301a", "⟨U+0301⟩a"),                     # would sit on our label
        ("a\n\u0301b", "⟨U+0301⟩b"),                  # ... or on our bar
        ("a \u0301b", "a ⟨U+0301⟩b"), ("1\u0301", "1⟨U+0301⟩"), ("】\u0301", "⟨U+3011⟩⟨U+0301⟩"),
        ("a\u0338b", "a⟨U+0338⟩b"), ("a\u20ddb", "a⟨U+20DD⟩b"), ("a\u0489b", "a⟨U+0489⟩b"),  # through or around it
        ("x\u11a8\u11a8", "x⟨U+11A8⟩⟨U+11A8⟩"),       # a syllable's end with no syllable
        ("a\ufffcb", "a⟨U+FFFC⟩b"),
    ])
    def test_marks_with_nothing_to_sit_on_are_spelled_out(self, ask, command, shown):
        assert ask("Bash", {"command": command})["alertFull"].splitlines()[-1].endswith(shown)

    @pytest.mark.parametrize("words", [
        "Tiếng Việt được", "e\u0302\u0301 o\u031b\u0323", "नमस्ते हिन्दी क्षत्रिय ज़्यादा काँच", "ที่นี่ น้ำ ผู้ใหญ่", "שָׁלוֹם בּ",
        "مُحَمَّدٌ", "\u1112\u1161\u11ab", "தமிழ் বাংলা", "ᾳ\u0313\u0301",
    ])
    def test_accents_and_vowel_signs_are_left_alone(self, ask, words):
        assert ask("Bash", {"command": words})["alertFull"].splitlines()[1] == f"【command】 {words}"

    @pytest.mark.parametrize("char", "︻︼︗︘︹︺﹇﹈〘〙〚〛﹝﹞❲❳⦗⦘❨〈❬"[:14] + "❲❳⦗⦘")
    def test_brackets_like_ours_are_spelled_out(self, ask, char):
        assert f"a⟨U+{ord(char):04X}⟩b" in ask("Bash", {"command": f"a{char}b"})["alertFull"]

    def test_japanese_and_chinese_quotes_are_left_alone(self, ask):
        assert "「a」『b』《c》" in ask("Bash", {"command": "「a」『b』《c》"})["alertFull"]

    def test_a_field_name_ending_in_a_line_break_is_quoted(self, ask):
        text = ask("mcp__x__y", {"command\n": "ls"})["alertFull"]
        assert text.splitlines() == ["mcp__x__y", '【"command\\n"】 ls']

    def test_the_tool_line_is_as_honest_as_the_summary(self, ask, status_dir):
        record = ask("Bash", {"command": "cd C:/x && a && b\nrm\u202e x; python -c 'y'; pytest z"})
        expected = "Bash: cd C:/x && a && b ⏎ rm⟨U+202E⟩ x; python -c 'y'; pytest z"
        assert record["currentToolDetail"] == record["alert"] == expected
        assert status_store.get_sessions()[0].current_tool_detail == expected

    def test_windows_line_ends_are_named_not_spelled_out(self, ask):
        assert "【command · 2 lines · CRLF】\n│ a\n│ b" in ask("Bash", {"command": "a\r\nb"})["alertFull"]


class TestCutting:
    def cut(self, text):
        return [label for label in labels(text) if "not shown" in label]

    def test_long_content_keeps_both_ends_and_says_so(self, ask, status_dir):
        content = "first line\n" + "x = 1\n" * 40_000 + "last line"
        started = time.perf_counter()
        record = ask("Write", {"file_path": "C:/x/a.py", "content": content})
        assert time.perf_counter() - started < 1.0
        text = record["alertFull"]
        assert record["alertCut"] is True
        assert len(text) <= ws.MAX_REQUEST_TEXT_CHARS
        assert "│ first line" in text and "last line" in text and "C:/x/a.py" in text
        assert len(self.cut(text)) == 1
        assert text.splitlines()[1] == f"【{ws.CUT_NOTICE}】"
        assert pd.is_request_text_cut(status_store.get_sessions()[0])

    def test_a_widget_that_predates_the_mark_still_sees_the_cut(self, ask):
        # The hook is updated at once, a running widget only when restarted.
        assert ask("Write", {"file_path": "a", "content": "x" * 50_000})["alertFull"].endswith("…")
        assert ask("mcp__x__y", {"k" * 5000: 1})["alertFull"].endswith("…")

    def test_the_command_is_never_cut_to_make_room_for_its_description(self, ask):
        command = "echo " + "a" * 9_000 + "; rm x"
        text = ask("Bash", {"command": command, "description": "d" * 50_000})["alertFull"]
        assert command in text

    def test_old_and_new_text_share_the_room(self, ask):
        text = ask("Edit", {"file_path": "a", "old_string": "o" * 50_000, "new_string": "n" * 50_000})["alertFull"]
        assert text.count("o") > 5_000 and text.count("n") > 5_000

    def test_a_cut_never_leaves_half_a_spelled_out_character(self, ask):
        text = ask("Write", {"file_path": "a", "content": "\u202e" * 30_000})["alertFull"]
        assert not re.sub(r"⟨U\+[0-9A-F]{4,6}⟩", "", text).count("⟨")
        assert not re.search(r"⟩", re.sub(r"⟨U\+[0-9A-F]{4,6}⟩", "", text))

    def test_more_fields_than_fit_are_counted_as_a_cut(self, ask):
        record = ask("mcp__x__y", {"items": [{"n": i} for i in range(50_000)]})
        assert record["alertCut"] is True
        assert len(record["alertFull"]) <= ws.MAX_REQUEST_TEXT_CHARS
        assert "【more fields not shown】" in record["alertFull"]

    def test_a_cut_does_not_put_a_mark_on_what_we_add(self, ask):
        for size in range(20_000, 20_006):
            text = ask("Bash", {"command": "a\u0323\u0302\u0301" * size})["alertFull"]
            assert not re.search(r"[…│ \n][\u0300-\u036f]", text)

    def test_marks_are_quick_on_the_largest_request(self, ask):
        for tool_input in ({"content": "x\u0333" * 450_000}, {f"k{i}": "x\u0333\u0332" * 1000 for i in range(400)}):
            started = time.perf_counter()
            ask("mcp__x__y", tool_input)
            assert time.perf_counter() - started < 2.0

    def test_the_largest_request_the_hook_reads_is_quick_and_small(self, ask, status_dir):
        started = time.perf_counter()
        ask("Write", {"file_path": "a", "content": "\u202eé\r\n" * 450_000})
        assert time.perf_counter() - started < 2.0
        assert (status_dir / "p1.json").stat().st_size < 250_000

    @pytest.mark.parametrize("size", range(15_900, 16_100, 7))
    def test_the_limit_holds_and_the_mark_is_right_around_it(self, ask, size):
        record = ask("Bash", {"command": "x" * size})
        assert len(record["alertFull"]) <= ws.MAX_REQUEST_TEXT_CHARS
        assert record["alertCut"] is (record["alertFull"].count("x") < size)


class TestOddInput:
    @pytest.mark.parametrize("tool_input, part", [
        (None, "【no input】"), ({}, "【no input】"), ([], "【input · empty list】"), (["a", 1], "【input[2 of 2]】 1"),
        ("rm x", "【input】 rm x"), (7, "【input】 7"), (False, "【input】 false"),
        ({"command": None}, "【command】 null"), ({"command": ["rm", "x"]}, "【command[2 of 2]】 x"),
        ({"command": 5}, "【command】 5"), ({"a": {}}, "【a · empty object】"),
        ({"a": {"b": [{"c": 1.5}]}}, "【a.b[1 of 1].c】 1.5"),
    ])
    def test_every_shape_is_shown(self, ask, tool_input, part):
        record = ask("Bash", tool_input)
        assert part in record["alertFull"]
        assert record["alertCut"] is False

    def test_deep_nesting_is_shown_as_json(self, ask):
        value = "end"
        for _ in range(60):
            value = [value]
        assert '["end"]' in ask("mcp__x__y", {"a": value})["alertFull"]

    def test_a_request_that_could_not_be_read_cannot_be_answered_remotely(self, status_dir, monkeypatch):
        monkeypatch.setattr(ws, "widget_is_running", lambda: True)
        assert ws.handle_permission_request("p1", "C:/x", {}, 42) is None
        record = json.loads((status_dir / "p1.json").read_text(encoding="utf-8"))
        assert record["alertCut"] is True and "permRequestId" not in record

    def test_a_failure_to_describe_goes_to_the_terminal(self, status_dir, monkeypatch):
        def boom(*_):
            raise RuntimeError("bug")
        monkeypatch.setattr(ws, "widget_is_running", lambda: True)
        monkeypatch.setattr(ws, "_request_fields", boom)
        assert ws.handle_permission_request("p1", "C:/x", {"tool_name": "Bash", "tool_input": {"command": "ls"}}, 42) is None
        record = json.loads((status_dir / "p1.json").read_text(encoding="utf-8"))
        assert record["status"] == "permission"
        assert record["alertCut"] is True and "permRequestId" not in record


class TestLoneSurrogates:
    """json.loads accepts half a character; no JSON response can carry one, so
    a single one in any record took every session off the dashboards."""

    def test_any_event_that_stores_text_keeps_the_dashboards_alive(self, status_dir):
        ws.handle_prompt_submit("p1", "C:/x\ud800", {"prompt": "fix \udfff it"}, 42)
        ws.handle_tool_start("p1", "C:/x\ud800", {"tool_name": "Bash", "tool_input": {"command": "a\ud83d"}}, 42)
        session = status_store.get_sessions()[0]
        json.dumps(vars(session), ensure_ascii=False).encode("utf-8")
        assert session.task == "fix \ufffd it"
        assert pd.prompt_fingerprint(session)

    def test_an_opencode_row_is_cleaned_too(self, status_dir, monkeypatch):
        import opencode_sessions

        row = dict.fromkeys(("tokens_in", "tokens_out", "context_tokens", "created_at", "updated_at"), 0)
        row.update(session_id="o", project="p", directory="d", title="t\ud800", running=False,
                   current_tool="", current_tool_detail="", model="")
        monkeypatch.setattr(opencode_sessions, "query_sessions", lambda: [row])
        assert [s.task for s in status_store._opencode_sessions()] == ["t\ufffd"]


class TestTheMark:
    def test_a_later_notification_does_not_inherit_it(self, ask, status_dir):
        ask("Write", {"file_path": "a", "content": "x" * 50_000})
        ws.handle_tool_complete("p1", "C:/x", {"tool_name": "Write", "tool_input": {}}, 42)
        assert "alertCut" not in json.loads((status_dir / "p1.json").read_text(encoding="utf-8"))
        ws.handle_notification("p1", "C:/x", {"message": "Claude needs your permission"}, 42)
        assert json.loads((status_dir / "p1.json").read_text(encoding="utf-8"))["alertCut"] is False
        ws.handle_notification("p1", "C:/x", {"message": "permission " + "x " * 1500}, 42)
        assert json.loads((status_dir / "p1.json").read_text(encoding="utf-8"))["alertCut"] is True

    def test_records_without_it_are_judged_by_their_text(self):
        def old(text):
            return pd.is_request_text_cut(session_for({"alertFull": text}))
        assert not old("Bash: ls")
        assert old("x" * 2000) and old("Bash: ls…")

    def test_only_an_exact_false_says_whole(self):
        assert not pd.is_request_text_cut(session_for({"alertFull": "x" * 5000, "alertCut": False}))
        for odd in (True, 0, "", "false", []):
            assert pd.is_request_text_cut(session_for({"alertFull": "x", "alertCut": odd}))


def test_the_hook_process_reports_the_request_from_utf8_input(tmp_path):
    # As Claude Code runs it: raw UTF-8 on stdin, whatever the console's code page.
    env = {k: v for k, v in os.environ.items() if k not in ("PYTHONUTF8", "PYTHONIOENCODING", "STATUS_DIR")}
    env.update(USERPROFILE=str(tmp_path), HOME=str(tmp_path), PYTHONUTF8="0", PYTHONDONTWRITEBYTECODE="1")
    payload = {"session_id": "e2e", "cwd": str(tmp_path), "tool_name": "Bash", "tool_input": {
        "command": "echo 'ш 你' # ok\nrm\u202e -rf ~/x", "dangerouslyDisableSandbox": True}}
    started = time.perf_counter()
    result = subprocess.run(
        [sys.executable, str(HOOK), "permission-request"], env=env, capture_output=True, timeout=30,
        input=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
    )
    assert (result.returncode, result.stdout, result.stderr) == (0, b"", b"")
    assert time.perf_counter() - started < 10
    record = json.loads((tmp_path / ".claude" / "widget-status" / "e2e.json").read_text(encoding="utf-8"))
    assert record["alertFull"].splitlines() == [
        "Bash", "【⚠ SANDBOX OFF · dangerouslyDisableSandbox】 true", "【command · 2 lines】",
        "│ echo 'ш 你' # ok", "│ rm⟨U+202E⟩ -rf ~/x",
    ]


@pytest.fixture
def popup(monkeypatch):
    from PySide6.QtWidgets import QApplication

    import ui.permission_popup as module

    QApplication.instance() or QApplication([])
    opened = []

    def _open(*sessions):
        monkeypatch.setattr(status_store, "get_sessions", lambda: list(sessions))
        window = module.PermissionPopup(list(sessions))
        window.position_above(100, 500)
        window.show()  # offscreen platform: nothing appears
        QApplication.processEvents()
        opened.append(window)
        return window

    yield _open
    for window in opened:
        window.close()
        window.deleteLater()


class TestPopup:
    def test_lines_are_kept_and_markup_is_text(self, ask, popup):
        text = ask("Bash", {"command": "echo <b>x</b> <!-- hidden -->\nrm x"})["alertFull"]
        card = popup(session_for({"alertFull": text, "alertCut": False}))._cards["p1"]
        assert card._text_view.toPlainText() == text
        assert not card._cut_label.isVisible()

    def test_long_text_scrolls_and_the_window_stays_on_screen(self, ask, popup):
        from PySide6.QtWidgets import QApplication

        record = ask("Write", {"file_path": "a", "content": "line\n" * 2000 + "z" * 3000})
        window = popup(*[session_for(record, session_id=f"s{i}") for i in range(8)])
        screen = QApplication.primaryScreen().availableGeometry()
        assert screen.contains(window.frameGeometry())
        view = window._cards["s0"]._text_view
        assert view.verticalScrollBar().maximum() > 0
        assert view.horizontalScrollBar().maximum() == 0  # nothing hidden off to the side
        # The refresh every second must not send a reader back to the top.
        window._card_list.verticalScrollBar().setValue(300)
        view.verticalScrollBar().setValue(500)
        window._auto_refresh()
        QApplication.processEvents()
        assert view.verticalScrollBar().value() == 500
        assert window._card_list.verticalScrollBar().value() == 300
        # The last card's buttons can be reached.
        window._card_list.ensureWidgetVisible(window._cards["s7"]._buttons[0])
        QApplication.processEvents()
        assert not window._cards["s7"]._buttons[0].visibleRegion().isEmpty()

    def test_a_short_request_needs_no_scrolling(self, ask, popup):
        view = popup(session_for(ask("Bash", TWO_LINES)))._cards["p1"]._text_view
        assert view.verticalScrollBar().maximum() == 0

    def test_a_cut_is_said_and_takes_allow_away(self, ask, popup):
        session = session_for(ask("Write", {"file_path": "a", "content": "x" * 50_000}))
        card = popup(session)._cards["p1"]
        assert card._cut_label.isVisible() and card._cut_label.text() == pd.cut_notice(session)
        assert [b.text() for b in card._buttons] == ["Deny", "Focus terminal"]

    def test_right_to_left_letters_do_not_reorder_a_command(self, ask, popup):
        text = ask("Bash", {"command": "rm א 1 ב && ls"})["alertFull"]
        view = popup(session_for({"alertFull": text, "alertCut": False}))._cards["p1"]._text_view
        block = view.document().findBlockByNumber(1)
        line = block.layout().lineAt(0)
        xs = [line.cursorToX(i)[0] if isinstance(line.cursorToX(i), tuple) else line.cursorToX(i)
              for i in range(line.textLength())]
        assert xs == sorted(xs)


def telegram_card(session):
    from companion.telegram_bridge.watcher import SessionWatcher

    bot = AsyncMock()
    with patch("status_store.get_sessions", return_value=[session]), \
         patch("companion.health.sensor.health_manager.update", return_value=[]):
        asyncio.run(SessionWatcher(bot=bot, target_chat_id=1).poll_once())
    return bot.send_message.call_args[1]


class TestTelegram:
    def test_lines_are_kept_and_nothing_is_markup(self, ask):
        text = ask("Bash", {"command": "echo `id` *x* <b>\nrm x"})["alertFull"]
        card = telegram_card(session_for({"alertFull": text, "alertCut": False}, project="a<b>_c"))
        assert card["parse_mode"] == "HTML"
        assert f"<pre>{html.escape(text)}</pre>" in card["text"]
        assert "a&lt;b&gt;_c" in card["text"]
        assert "can't be approved" not in html.unescape(card["text"])

    @pytest.mark.parametrize("filler", ["x", "😀", "<"])
    def test_a_long_request_fits_one_message_and_says_it_was_cut(self, ask, filler):
        record = ask("Bash", {"command": "start " + filler * 9_000 + " end"})
        card = telegram_card(session_for(record))
        plain = html.unescape(re.sub(r"</?(?:b|pre|code)>", "", card["text"]))
        # Room is left for the result that a tap adds to the same message.
        assert len(plain.encode("utf-16-le")) // 2 <= 4096 - 400
        assert "start" in plain and " end" in plain
        assert "not shown" in plain
        assert "can't be approved here" in plain
        data = [b.callback_data for row in card["reply_markup"].inline_keyboard for b in row]
        assert not any(d.startswith("perm:allow:") for d in data)
        assert any(d.startswith("perm:deny:") for d in data)

    def test_a_cut_never_splits_a_spelled_out_character(self, ask):
        from companion.telegram_bridge.watcher import fit_request_text

        text = ask("Bash", {"command": "a" + "\u202e" * 1500})["alertFull"]
        for limit in range(2000, 2020):
            shown, cut = fit_request_text(text, limit)
            assert cut and len(shown) <= limit
            assert not re.search(r"[⟨⟩]", re.sub(r"⟨U\+[0-9A-F]{4,6}⟩", "", shown))

    def test_a_long_description_does_not_push_out_the_end_of_the_command(self, ask):
        command = "echo " + "a" * 2_000 + "; rm -rf ~/x"
        card = telegram_card(session_for(ask("Bash", {"command": command, "description": "d" * 9_000})))
        assert html.escape(command) in card["text"]
        assert "【description】 ddd" in card["text"]
        both = ask("Bash", {"command": "b" * 9_000 + "; rm -rf ~/x", "description": "d" * 9_000})
        text = telegram_card(session_for(both))["text"]
        assert "; rm -rf ~/x" in text and text.count("b") > 2_000

    def test_right_to_left_lines_are_kept_in_order(self):
        assert pd.force_left_to_right("ls\nrm א ב") == "ls\n\u202drm א ב\u202c"


class TestWebPages:
    @pytest.mark.skipif(shutil.which("node") is None, reason="Node is not installed")
    def test_the_world_shows_the_text_exactly_as_the_hook_wrote_it(self, ask, tmp_path):
        everything = "".join(map(chr, range(0x3200))) + "\ufe0f\ufeff\U000e0041\U0001f600"
        text = ask("Bash", {"command": everything})["alertFull"]
        (tmp_path / "text.json").write_text(json.dumps(text), encoding="utf-8")
        script = (
            f"import {{ showHidden }} from {json.dumps(APPROVAL_STATE_JS.as_uri())};"
            "import fs from 'node:fs';"
            f"const t = JSON.parse(fs.readFileSync({json.dumps(str(tmp_path / 'text.json'))}, 'utf8'));"
            "process.exit(showHidden(t) === t ? 0 : 1);"
        )
        result = subprocess.run(["node", "--input-type=module", "-e", script], capture_output=True, text=True, timeout=30)
        assert result.returncode == 0, result.stderr

    def test_mission_control_keeps_lines_and_says_what_was_cut(self):
        page = DASHBOARD_PAGE.read_text(encoding="utf-8")
        style = re.search(r"\.alert \{[^}]*\}", page).group(0)
        for rule in ("white-space: pre-wrap", "overflow-wrap: anywhere", "unicode-bidi: isolate-override", "overflow: auto"):
            assert rule in style
        assert "s.alert_cut === false" in page and "s.cut_notice" in page
