import os
import shutil
import sqlite3
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(ROOT / "hooks"))

# Set in the real environment, not monkeypatched, so hook subprocesses inherit
# it: one run against a fake HOME sidesteps the widget's single-instance lock
# and leaves a stray copy on the developer's desktop.
os.environ["WIDGET_NO_SPAWN"] = "1"


import pytest


# Test modules that exercise the real claude_quota / recent_projects code and
# so must not see the stubs below.
REAL_IO_MODULES = (
    "test_claude_quota",
    "test_antigravity_quota",
    "test_recent_projects",
    "test_aicredits_credits",
    "test_opencode_sessions",
)
# test_note_sources drives discovery against fake home/APPDATA trees itself.
REAL_NOTE_DISCOVERY_MODULES = ("test_note_sources",)
# The session-learner tests build fake home/status trees and inject every path.
REAL_SESSION_LEARNER_MODULES = ("test_session_learner", "test_session_parsers", "test_session_scrub")


@pytest.fixture(autouse=True)
def isolate_ui_io(request, monkeypatch):
    """Keeps every test off the real machine: no Claude plan-quota network
    fetch (it would use the developer's real login token) and no scan of the
    real ~/.claude/projects. Autouse because opting in per file was easy to
    forget for the next test that builds a MainWindow. Tests that care
    re-patch these; the modules testing the real implementations are skipped."""
    if request.module.__name__.rpartition(".")[2] in REAL_IO_MODULES:
        return

    import aicredits_credits
    import antigravity_quota
    import claude_quota
    import recent_projects

    monkeypatch.setattr(
        claude_quota,
        "get_quota",
        lambda force=False: {"status": "uninitialized", "limits": [], "formatted": "..."},
    )
    # Never read the developer's real ~/.gemini discovery files or local RPC.
    monkeypatch.setattr(
        antigravity_quota,
        "get_quota",
        lambda force=False: {"status": "uninitialized", "models": [], "formatted": "..."},
    )
    # Without this a developer's real akm- key in companion/data/config.json
    # would make every MainWindow test hit the AICredits API.
    monkeypatch.setattr(
        aicredits_credits,
        "get_credits",
        lambda force=False: {"status": "uninitialized", "balance_inr": None, "formatted": "..."},
    )
    monkeypatch.setattr(
        recent_projects, "discover_recent_projects", lambda *args, **kwargs: []
    )
    # status_store.get_sessions() reads the developer's real OpenCode database
    # unless a test opts in; no window test should see live sessions on this PC.
    import opencode_sessions
    monkeypatch.setattr(opencode_sessions, "query_sessions", lambda *args, **kwargs: [])


@pytest.fixture(scope="session", autouse=True)
def profile_db_guard(tmp_path_factory):
    """Keeps the whole run off the real profile database.

    Session-wide, because some tests leave a background thread running: with a
    per-test redirect alone, the real path came back for a moment between two
    tests and such a thread could catch it. Yields the empty, migrated
    template each test copies, and the list of attempts on the real file."""
    from companion.brain import memory

    folder = tmp_path_factory.mktemp("profile")
    template = folder / "template.db"
    memory.init_db(db_path=template)
    between_tests = folder / "between_tests.db"
    shutil.copyfile(template, between_tests)

    real_path = memory.DB_PATH.resolve()
    real_connect = sqlite3.connect
    opened_real = []

    def guarded_connect(database, *args, **kwargs):
        name = str(database)
        if real_path.name in name and (
            name.startswith("file:") or Path(name).resolve() == real_path
        ):
            opened_real.append(name)
            raise AssertionError(f"test opened the real profile database: {name}")
        return real_connect(database, *args, **kwargs)

    with pytest.MonkeyPatch.context() as patch:
        patch.setattr(memory, "DB_PATH", between_tests)
        patch.setattr(sqlite3, "connect", guarded_connect)
        yield template, opened_real


@pytest.fixture(autouse=True)
def isolate_profile_db(monkeypatch, tmp_path_factory, profile_db_guard):
    """Gives each test its own profile database, and fails it if the real one
    was opened. Checking at teardown matters: much of the companion swallows
    database errors by design, so the guard's exception alone could vanish."""
    from companion.brain import memory

    template, opened_real = profile_db_guard
    # Copied, because running the migrations 900 times would dominate the suite.
    test_db = tmp_path_factory.mktemp("profile") / "test_profile.db"
    shutil.copyfile(template, test_db)
    monkeypatch.setattr(memory, "DB_PATH", test_db)
    opened_real.clear()
    yield
    assert not opened_real, "test opened the real profile database"


@pytest.fixture(autouse=True)
def isolate_note_discovery(request, monkeypatch):
    """Keeps Rafiq's knowledge hub off the developer's real Obsidian vault,
    ~/.claude/projects/*/memory and Antigravity brain. Window and chat tests
    reach list_markdown_notes() indirectly, which would otherwise walk them."""
    if request.module.__name__.rpartition(".")[2] in REAL_NOTE_DISCOVERY_MODULES:
        return

    from companion.brain import note_sources

    monkeypatch.setattr(note_sources, "discover_note_sources", lambda *args, **kwargs: [])
    monkeypatch.setattr(note_sources, "summary_dirs_resolved", lambda *args, **kwargs: frozenset())


@pytest.fixture(autouse=True)
def isolate_qt_listener_state():
    """Each QApplication is shared for the whole session, but a MainWindow
    registers bound listeners on module-global lists that are never cleaned up
    and posts queued slot calls onto the shared event queue. A window built by
    one test therefore keeps receiving credits/quota fan-outs - and its still
    queued calls run - during a later test, against that test's monkeypatched
    get_credits/get_quota. That is why the listener thread-hop tests pass alone
    and see many extra calls in the full suite. Give every test its own empty
    listener lists and drain the queue afterwards so nothing crosses tests."""
    from PySide6.QtWidgets import QApplication

    import aicredits_credits
    import antigravity_quota
    import claude_quota
    import openrouter_credits

    modules = (openrouter_credits, aicredits_credits, claude_quota, antigravity_quota)
    saved = [(module, list(module._listeners)) for module in modules]
    for module in modules:
        module._listeners = []

    yield

    for module in modules:
        module._listeners = []
    app = QApplication.instance()
    if app is not None:
        for _ in range(3):
            app.processEvents()
    for module, listeners in saved:
        module._listeners = listeners


@pytest.fixture(autouse=True)
def isolate_session_learner(request, monkeypatch):
    """Keeps the session learner off the developer's real ~/.claude/projects,
    ~/.gemini transcripts and live developer_profile.db. Nothing in the window
    tests should ever start it, but this makes a stray tick a no-op rather than
    a summary written to the real brain. The learner's own test modules inject
    every path and so are skipped."""
    if request.module.__name__.rpartition(".")[2] in REAL_SESSION_LEARNER_MODULES:
        return

    from companion import session_learner

    monkeypatch.setattr(session_learner, "discover_transcripts", lambda *args, **kwargs: [])
    monkeypatch.setattr(session_learner, "start_in_thread", lambda *args, **kwargs: None)
