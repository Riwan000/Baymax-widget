"""Opening a project's folder or a terminal in it. Nothing is ever launched."""

from pathlib import Path
import subprocess

import pytest

from companion import project_opener

ODD_NAMES = (
    "a & b", "a^b", "it's (new)", "-NoExit", "--help", "a,b", "caf\u00e9 \u65e5\u672c", "[x]",
    "tool.exe", "run.bat", "setup.cmd", "$(calc)", "`calc`",
)
WT_SPECIAL_NAMES = ("a;calc", "%TEMP%", "100%")


@pytest.fixture
def launched(tmp_path, monkeypatch):
    """Records launches instead of making them; Windows Terminal is installed."""
    calls = {"startfile": [], "popen": []}
    alias = tmp_path / "local" / "Microsoft" / "WindowsApps" / "wt.exe"
    alias.parent.mkdir(parents=True)
    alias.write_bytes(b"")
    monkeypatch.setenv("LOCALAPPDATA", str(tmp_path / "local"))
    monkeypatch.setattr(project_opener.os, "startfile", lambda *a: calls["startfile"].append(a))
    monkeypatch.setattr(
        project_opener.subprocess, "Popen", lambda argv, **k: calls["popen"].append((argv, k))
    )
    calls["wt"] = alias
    return calls


def folder(tmp_path, name):
    path = tmp_path / "code" / name
    path.mkdir(parents=True)
    return path


@pytest.mark.parametrize("name", ODD_NAMES + WT_SPECIAL_NAMES)
def test_folder_can_only_be_explored_never_run(tmp_path, launched, name):
    path = folder(tmp_path, name)
    assert project_opener.open_folder(path) is True
    # The backslash keeps "tool" from meaning a neighbouring tool.exe.
    assert launched["startfile"] == [(f"{path}\\", "explore")]
    assert launched["popen"] == []


@pytest.mark.parametrize("name", ODD_NAMES)
def test_terminal_gets_the_folder_as_one_argument(tmp_path, launched, name):
    path = folder(tmp_path, name)
    assert project_opener.open_terminal(path) is True
    [(argv, options)] = launched["popen"]
    assert argv == [str(launched["wt"]), "-w", "new", "new-tab", "-d", str(path)]
    # Not the project: a bare shell name in a profile would be looked up there.
    assert options == {"cwd": project_opener._system_directory()}


@pytest.mark.parametrize("name", WT_SPECIAL_NAMES)
def test_names_windows_terminal_would_interpret_go_to_powershell(tmp_path, launched, name):
    path = folder(tmp_path, name)
    assert project_opener.open_terminal(path) is True
    [(argv, options)] = launched["popen"]
    assert argv == [project_opener._powershell(), "-NoExit"]
    assert options == {"cwd": str(path), "creationflags": subprocess.CREATE_NEW_CONSOLE}


@pytest.mark.parametrize("local", ["", "relative", "C:\\no-such-folder"])
def test_powershell_is_used_without_windows_terminal(tmp_path, launched, monkeypatch, local):
    monkeypatch.setenv("LOCALAPPDATA", local)
    assert project_opener.open_terminal(folder(tmp_path, "app")) is True
    [(argv, _)] = launched["popen"]
    assert argv[0] == project_opener._powershell()


def test_programs_planted_in_the_current_folder_or_path_are_not_used(tmp_path, launched, monkeypatch):
    path = folder(tmp_path, "app")
    for name in ("wt.exe", "powershell.exe", "explorer.exe"):
        (path / name).write_bytes(b"MZ")
    monkeypatch.chdir(path)
    monkeypatch.setenv("PATH", str(path))
    monkeypatch.setenv("SystemRoot", str(path))
    project_opener.open_terminal(path)
    launched["wt"].unlink()
    project_opener.open_terminal(path)
    programs = [Path(argv[0]) for argv, _ in launched["popen"]]
    assert programs == [launched["wt"], Path(project_opener._powershell())]
    assert programs[1].is_file() and path not in programs[1].parents


def test_a_broken_windows_terminal_falls_back_to_powershell(tmp_path, launched, monkeypatch):
    tried = []

    def popen(argv, **options):
        tried.append(argv[0])
        if argv[0].endswith("wt.exe"):
            raise OSError("uninstalled")

    monkeypatch.setattr(project_opener.subprocess, "Popen", popen)
    assert project_opener.open_terminal(folder(tmp_path, "app")) is True
    assert tried == [str(launched["wt"]), project_opener._powershell()]


def test_failures_are_reported_not_raised(tmp_path, launched, monkeypatch):
    path = folder(tmp_path, "app")

    def boom(*args, **kwargs):
        raise OSError("no")

    monkeypatch.setattr(project_opener.os, "startfile", boom)
    monkeypatch.setattr(project_opener.subprocess, "Popen", boom)
    assert project_opener.open_folder(path) is False
    assert project_opener.open_terminal(path) is False
    monkeypatch.setattr(project_opener, "_system_directory", boom)
    assert project_opener.open_terminal(path) is False


@pytest.mark.parametrize("path", [
    "", "app", "C:", "C:\\", "C:app", "\\app", "\\\\server\\share\\app", "//server/share/app",
    "\\\\?\\C:\\Windows", "\\\\.\\C:\\Windows", "C:\\no\\such\\folder", "C:\\a\0b",
], ids=repr)
def test_anything_but_a_local_folder_is_refused(launched, path):
    assert project_opener.open_folder(path) is False
    assert project_opener.open_terminal(path) is False
    assert launched["startfile"] == launched["popen"] == []


def test_a_network_path_is_refused_without_touching_it(launched, monkeypatch):
    def touched(path):
        raise AssertionError(f"looked at {path}")

    monkeypatch.setattr(project_opener.Path, "is_dir", touched)
    assert project_opener.open_folder("\\\\server\\share\\app") is False


def test_a_file_is_refused(tmp_path, launched):
    program = folder(tmp_path, "app") / "tool.exe"
    program.write_bytes(b"MZ")
    assert project_opener.open_folder(program) is False
    assert project_opener.open_terminal(program) is False
    assert launched["startfile"] == launched["popen"] == []
