"""Tests for recent_projects.discover_recent_projects against a fake ~/.claude/projects."""

import json
import os

import pytest

import recent_projects


@pytest.fixture(autouse=True)
def fresh_cache():
    recent_projects.clear_cache()
    yield
    recent_projects.clear_cache()


def make_transcript(projects_dir, folder, name, cwd, mtime, lines=None):
    directory = projects_dir / folder
    directory.mkdir(parents=True, exist_ok=True)
    path = directory / name
    body = lines if lines is not None else [json.dumps({"type": "user", "cwd": str(cwd)})]
    path.write_text("\n".join(body) + "\n", encoding="utf-8")
    os.utime(path, (mtime, mtime))
    return path


@pytest.fixture
def projects(tmp_path):
    directory = tmp_path / "projects"
    directory.mkdir()
    return directory


def make_dir(tmp_path, name):
    path = tmp_path / name
    path.mkdir()
    return path


class TestDiscovery:
    def test_returns_newest_first_with_expected_fields(self, tmp_path, projects):
        old = make_dir(tmp_path, "old")
        new = make_dir(tmp_path, "new")
        make_transcript(projects, "a", "s.jsonl", old, 1000)
        newest = make_transcript(projects, "b", "s.jsonl", new, 2000)

        result = recent_projects.discover_recent_projects(projects_dir=projects)

        assert [r["name"] for r in result] == ["new", "old"]
        assert result[0]["path"] == os.path.normpath(str(new))
        assert result[0]["modified_at"] == 2000
        assert result[0]["session_file"] == str(newest)

    def test_respects_limit(self, tmp_path, projects):
        for index in range(4):
            make_transcript(projects, f"f{index}", "s.jsonl", make_dir(tmp_path, f"p{index}"), 1000 + index)

        result = recent_projects.discover_recent_projects(limit=2, projects_dir=projects)

        assert [r["name"] for r in result] == ["p3", "p2"]

    def test_cwd_comes_from_file_not_folder_name(self, tmp_path, projects):
        real = make_dir(tmp_path, "my-app")
        make_transcript(projects, "totally-unrelated-folder-name", "s.jsonl", real, 1000)

        result = recent_projects.discover_recent_projects(projects_dir=projects)

        assert result[0]["path"] == os.path.normpath(str(real))

    def test_uses_newest_transcript_in_folder(self, tmp_path, projects):
        first = make_dir(tmp_path, "first")
        second = make_dir(tmp_path, "second")
        make_transcript(projects, "f", "old.jsonl", first, 1000)
        make_transcript(projects, "f", "new.jsonl", second, 2000)

        result = recent_projects.discover_recent_projects(projects_dir=projects)

        assert [r["name"] for r in result] == ["second"]

    def test_skips_malformed_lines_before_cwd(self, tmp_path, projects):
        real = make_dir(tmp_path, "proj")
        lines = ["not json{{", "[1, 2]", json.dumps({"type": "summary"}), json.dumps({"cwd": str(real)})]
        make_transcript(projects, "f", "s.jsonl", real, 1000, lines=lines)

        result = recent_projects.discover_recent_projects(projects_dir=projects)

        assert result[0]["name"] == "proj"

    def test_falls_back_to_older_transcript_when_newest_has_no_cwd(self, tmp_path, projects):
        real = make_dir(tmp_path, "proj")
        make_transcript(projects, "f", "older.jsonl", real, 1000)
        make_transcript(projects, "f", "stub.jsonl", real, 2000, lines=[json.dumps({"type": "summary"})])

        result = recent_projects.discover_recent_projects(projects_dir=projects)

        assert result[0]["name"] == "proj"
        assert result[0]["modified_at"] == 2000

    def test_only_reads_a_bounded_head_of_huge_transcripts(self, tmp_path, projects):
        real = make_dir(tmp_path, "proj")
        filler = json.dumps({"type": "assistant", "text": "x" * 1000})
        lines = [filler] * 200 + [json.dumps({"cwd": str(real)})]  # cwd far past the cap
        make_transcript(projects, "f", "s.jsonl", real, 1000, lines=lines)

        assert recent_projects.discover_recent_projects(projects_dir=projects) == []

    def test_pathologically_nested_line_only_skips_its_own_folder(self, tmp_path, projects):
        good = make_dir(tmp_path, "good")
        make_transcript(projects, "good", "s.jsonl", good, 1000)
        # A deeply nested line makes json.loads raise RecursionError (not a
        # ValueError); it used to blank the whole list.
        make_transcript(projects, "bad", "s.jsonl", good, 2000, lines=["[" * 50000])

        result = recent_projects.discover_recent_projects(projects_dir=projects)

        assert [r["name"] for r in result] == ["good"]

    def test_unexpected_error_in_one_transcript_only_skips_that_transcript(
        self, tmp_path, projects, monkeypatch
    ):
        good = make_dir(tmp_path, "good")
        other = make_dir(tmp_path, "other")
        make_transcript(projects, "good", "s.jsonl", good, 1000)
        bad = make_transcript(projects, "other", "s.jsonl", other, 2000)
        real_read_cwd = recent_projects._read_cwd

        def flaky(transcript):
            if str(transcript) == str(bad):
                raise RuntimeError("boom")
            return real_read_cwd(transcript)

        monkeypatch.setattr(recent_projects, "_read_cwd", flaky)

        result = recent_projects.discover_recent_projects(projects_dir=projects)

        assert [r["name"] for r in result] == ["good"]


class TestFiltering:
    def test_dedupes_same_path_keeping_newest(self, tmp_path, projects):
        real = make_dir(tmp_path, "proj")
        make_transcript(projects, "enc-a", "s.jsonl", real, 1000)
        make_transcript(projects, "enc-b", "s.jsonl", str(real).upper() if os.name == "nt" else real, 3000)

        result = recent_projects.discover_recent_projects(projects_dir=projects)

        assert len(result) == 1
        assert result[0]["modified_at"] == 3000

    def test_skips_paths_that_no_longer_exist(self, tmp_path, projects):
        make_transcript(projects, "f", "s.jsonl", tmp_path / "deleted", 1000)

        assert recent_projects.discover_recent_projects(projects_dir=projects) == []

    def test_excludes_live_session_paths(self, tmp_path, projects):
        live = make_dir(tmp_path, "live")
        other = make_dir(tmp_path, "other")
        make_transcript(projects, "a", "s.jsonl", live, 2000)
        make_transcript(projects, "b", "s.jsonl", other, 1000)

        result = recent_projects.discover_recent_projects(
            projects_dir=projects, exclude_paths=[str(live) + os.sep]
        )

        assert [r["name"] for r in result] == ["other"]

    def test_excluded_projects_do_not_eat_the_limit(self, tmp_path, projects):
        live = make_dir(tmp_path, "live")
        other = make_dir(tmp_path, "other")
        make_transcript(projects, "a", "s.jsonl", live, 2000)
        make_transcript(projects, "b", "s.jsonl", other, 1000)

        result = recent_projects.discover_recent_projects(
            limit=1, projects_dir=projects, exclude_paths=[str(live)]
        )

        assert [r["name"] for r in result] == ["other"]

    def test_ignores_nested_subagent_transcripts(self, tmp_path, projects):
        real = make_dir(tmp_path, "proj")
        nested = projects / "f" / "session-id" / "subagents"
        nested.mkdir(parents=True)
        (nested / "agent.jsonl").write_text(json.dumps({"cwd": str(real)}) + "\n", encoding="utf-8")

        assert recent_projects.discover_recent_projects(projects_dir=projects) == []


class TestRobustness:
    def test_missing_directory_returns_empty(self, tmp_path):
        assert recent_projects.discover_recent_projects(projects_dir=tmp_path / "nope") == []

    def test_unexpected_error_returns_empty(self, tmp_path, projects, monkeypatch):
        def boom(*args):
            raise RuntimeError("disk exploded")

        monkeypatch.setattr(recent_projects, "_compute", boom)

        assert recent_projects.discover_recent_projects(projects_dir=projects) == []

    def test_honors_claude_config_dir(self, tmp_path, monkeypatch):
        config = tmp_path / "cfg"
        real = make_dir(tmp_path, "proj")
        make_transcript(config / "projects", "f", "s.jsonl", real, 1000)
        monkeypatch.setenv("CLAUDE_CONFIG_DIR", str(config))

        result = recent_projects.discover_recent_projects()

        assert [r["name"] for r in result] == ["proj"]


class TestCache:
    def test_second_call_within_ttl_does_not_rescan(self, tmp_path, projects, monkeypatch):
        real = make_dir(tmp_path, "proj")
        make_transcript(projects, "f", "s.jsonl", real, 1000)
        recent_projects.discover_recent_projects(projects_dir=projects)

        def boom(*args):
            raise AssertionError("rescanned")

        monkeypatch.setattr(recent_projects, "_compute", boom)

        assert len(recent_projects.discover_recent_projects(projects_dir=projects)) == 1

    def test_rescans_after_ttl(self, tmp_path, projects, monkeypatch):
        real = make_dir(tmp_path, "proj")
        make_transcript(projects, "f", "s.jsonl", real, 1000)
        recent_projects.discover_recent_projects(projects_dir=projects)
        make_transcript(projects, "g", "s.jsonl", make_dir(tmp_path, "proj2"), 2000)
        monkeypatch.setattr(recent_projects, "CACHE_TTL_SECONDS", -1.0)

        assert len(recent_projects.discover_recent_projects(projects_dir=projects)) == 2

    def test_mutating_returned_list_does_not_poison_cache(self, tmp_path, projects):
        make_transcript(projects, "f", "s.jsonl", make_dir(tmp_path, "proj"), 1000)
        first = recent_projects.discover_recent_projects(projects_dir=projects)
        first[0]["name"] = "mutated"
        first.clear()

        assert recent_projects.discover_recent_projects(projects_dir=projects)[0]["name"] == "proj"
