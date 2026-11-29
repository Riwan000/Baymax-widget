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
