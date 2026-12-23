"""project_location against real git repositories, and against the harness itself."""

import json
import os
from pathlib import Path
import subprocess
import sys

import pytest

from companion import personal_os, project_location

MARKER = project_location.HARNESS_MARKER


def git(cwd, *args):
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    return subprocess.run(
        ["git", "-c", "user.name=t", "-c", "user.email=t@example.com",
         "-c", "protocol.file.allow=always", *args],
        cwd=cwd, env=env, check=True, capture_output=True, text=True,
    ).stdout


@pytest.fixture(scope="module")
def repos(tmp_path_factory):
    """One repo with a nested harness project, a linked worktree and a
    submodule. Shared because git processes are slow and nothing writes to it."""
    base = tmp_path_factory.mktemp("Repos").resolve()
    library = base / "Library"
    library.mkdir()
    git(library, "init", "-q")
    git(library, "commit", "-q", "--allow-empty", "-m", "x")

    main = base / "MainRepo"
    nested = main / "Apps" / "Web"
    nested.mkdir(parents=True)
    (main / "src").mkdir()
    (main / "src" / "a.txt").write_text("a", encoding="utf-8")
    (main / MARKER).write_text("{}", encoding="utf-8")
    (nested / MARKER).write_text("{}", encoding="utf-8")
    git(main, "init", "-q")
    git(main, "submodule", "add", "-q", str(library), "vendor")
    git(main, "add", "-A")
    git(main, "commit", "-q", "-m", "x")
    git(main, "worktree", "add", "-q", str(base / "tree"), "-b", "side")
    return {
        "main": main, "nested": nested, "submodule": main / "vendor",
        "worktree": base / "tree", "worktree_nested": base / "tree" / "Apps" / "Web",
    }


@pytest.mark.parametrize("name", ["main", "nested", "submodule", "worktree", "worktree_nested"])
def test_git_location_matches_real_git(repos, name):
    folder = repos[name]
    common, top = git(folder, "rev-parse", "--git-common-dir", "--show-toplevel").splitlines()
    assert project_location.git_location(folder) == (
        Path(top).resolve(), (folder / common).resolve()
    )


@pytest.mark.parametrize("name", ["main", "nested", "submodule", "worktree", "worktree_nested"])
def test_state_dir_matches_the_harness(repos, name, monkeypatch):
    harness = os.environ.get("ENGINEER_HARNESS_DIR")
    if not harness:
        pytest.skip("ENGINEER_HARNESS_DIR not set")
    monkeypatch.syspath_prepend(str(Path(harness) / "hooks"))
    import harness_state

    assert project_location.harness_state_dir(repos[name]) == harness_state.state_dir(repos[name])
    sys.modules.pop("harness_state", None)


def test_worktrees_and_subfolders_belong_to_the_main_checkout(repos):
    root = project_location.project_root
    assert root(repos["main"] / "src") == repos["main"]
    assert root(repos["worktree"]) == repos["main"]
    assert root(repos["worktree"] / "src") == repos["main"]


def test_nested_harness_projects_and_submodules_stay_separate(repos):
    root = project_location.project_root
    assert root(repos["nested"]) == repos["nested"]
    assert root(repos["worktree_nested"]) == repos["nested"]
    assert root(repos["submodule"]) == repos["submodule"]


@pytest.mark.skipif(os.name != "nt", reason="case-insensitive paths")
def test_lowercased_path_finds_the_same_project_and_state(repos):
    lowered = str(repos["nested"]).lower()
    assert project_location.project_root(lowered) == repos["nested"]
    assert project_location.harness_state_dir(lowered) == project_location.harness_state_dir(
        repos["nested"]
    )


def test_plain_folder_is_its_own_project(tmp_path):
    assert project_location.project_root(tmp_path) == tmp_path.resolve()
    assert project_location.project_root("") is None
    assert project_location.harness_state_dir(tmp_path) == (
        tmp_path.resolve() / project_location.LOCAL_STATE_DIR_NAME
    )


def test_empty_git_folder_is_ignored_like_git_does(repos):
    fake = repos["main"] / "src" / "fake"
    (fake / ".git").mkdir(parents=True)
    (fake / ".git" / "HEAD").write_text("ref: refs/heads/x", encoding="utf-8")
    assert project_location.git_location(fake)[0] == repos["main"]


def test_pruned_worktree_is_not_a_repo_like_git_says(repos):
    orphan = repos["main"] / "src" / "orphan"
    orphan.mkdir()
    (orphan / ".git").write_text("gitdir: C:/nowhere/worktrees/orphan", encoding="utf-8")
    with pytest.raises(subprocess.CalledProcessError):
        git(orphan, "rev-parse", "--git-common-dir")
    assert project_location.git_location(orphan) is None
    # Not that repo's worktree any more, but still inside the harness project.
    assert project_location.project_root(orphan) == repos["main"]


def _write_state(folder, text):
    state_dir = project_location.harness_state_dir(folder)
    state_dir.mkdir(parents=True, exist_ok=True)
    (state_dir / "state.json").write_text(text, encoding="utf-8")


def test_stage_is_read_from_the_git_dir_and_nested_projects_differ(repos):
    _write_state(repos["main"], json.dumps({"currentStage": 6}))
    _write_state(repos["nested"], json.dumps({"currentStage": 3}))
    read = personal_os.read_harness_stage
    assert read(str(repos["main"]))["stage_id"] == 6
    assert read(str(repos["worktree"]))["stage_id"] == 6
    assert read(str(repos["nested"]))["stage_id"] == 3


def test_stage_survives_a_half_written_state_file(tmp_path):
    (tmp_path / MARKER).write_text("{}", encoding="utf-8")
    read = personal_os.read_harness_stage
    assert read(str(tmp_path))["source"] == "marker_only"

    _write_state(tmp_path, json.dumps({"currentStage": 5}))
    assert (read(str(tmp_path))["stage_id"], read(str(tmp_path))["source"]) == (5, "harness")

    _write_state(tmp_path, '{"currentSta')
    stale = read(str(tmp_path))
    assert (stale["stage_id"], stale["source"]) == (5, "stale")

    _write_state(tmp_path, json.dumps({"currentStage": 7, "profile": "full"}))
    assert (read(str(tmp_path))["stage_id"], read(str(tmp_path))["source"]) == (7, "harness")


def test_half_written_marker_keeps_the_stage(tmp_path):
    (tmp_path / MARKER).write_text('{"schema', encoding="utf-8")
    _write_state(tmp_path, json.dumps({"currentStage": 5}))
    assert personal_os.read_harness_stage(str(tmp_path))["stage_id"] == 5


def test_corrupt_state_that_was_never_readable_gives_no_stage(tmp_path):
    (tmp_path / MARKER).write_text("{}", encoding="utf-8")
    _write_state(tmp_path, "[]")
    assert personal_os.read_harness_stage(str(tmp_path))["stage_id"] is None
