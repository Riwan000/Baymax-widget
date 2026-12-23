import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "hooks"))


import pytest


# Test modules that exercise the real claude_quota / recent_projects code and
# so must not see the stubs below.
REAL_IO_MODULES = ("test_claude_quota", "test_recent_projects")


@pytest.fixture(autouse=True)
def isolate_ui_io(request, monkeypatch):
    """Keeps every test off the real machine: no Claude plan-quota network
    fetch (it would use the developer's real login token) and no scan of the
    real ~/.claude/projects. Autouse because opting in per file was easy to
    forget for the next test that builds a MainWindow. Tests that care
    re-patch these; the modules testing the real implementations are skipped."""
    if request.module.__name__.rpartition(".")[2] in REAL_IO_MODULES:
        return

    import claude_quota
    import recent_projects

    monkeypatch.setattr(
        claude_quota,
        "get_quota",
        lambda force=False: {"status": "uninitialized", "limits": [], "formatted": "..."},
    )
    monkeypatch.setattr(
        recent_projects, "discover_recent_projects", lambda *args, **kwargs: []
    )


@pytest.fixture(scope="session")
def profile_db_template(tmp_path_factory):
    """One empty, fully migrated profile database, copied per test."""
    from companion.brain import memory

    path = tmp_path_factory.mktemp("profile") / "template.db"
    memory.init_db(db_path=path)
    return path


@pytest.fixture(autouse=True)
def isolate_profile_db(monkeypatch, tmp_path_factory, profile_db_template):
    """Points the default profile database at a throwaway copy and fails any
    test that still opens the real one."""
    from companion.brain import memory

    real_path = memory.DB_PATH.resolve()
    opened_real = []
    real_connect = sqlite3.connect

    def guarded_connect(database, *args, **kwargs):
        name = str(database)
        if real_path.name in name and (
            name.startswith("file:") or Path(name).resolve() == real_path
        ):
            opened_real.append(name)
            raise AssertionError(f"test opened the real profile database: {name}")
        return real_connect(database, *args, **kwargs)

    test_db = tmp_path_factory.mktemp("profile") / "test_profile.db"
    shutil.copyfile(profile_db_template, test_db)
    monkeypatch.setattr(memory, "DB_PATH", test_db)
    monkeypatch.setattr(sqlite3, "connect", guarded_connect)
    yield
    assert not opened_real, "test opened the real profile database"
