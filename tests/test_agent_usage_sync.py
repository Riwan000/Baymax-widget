"""hooks/agent_usage.py is a synced copy of engineer-harness/harness_core/agent_usage.py.

Set ENGINEER_HARNESS_DIR to the harness checkout to enforce the copy is byte-identical
(line endings ignored); without it the drift check is skipped. Re-sync from the harness with
    python -m harness_cli sync-usage --target <this repo>
"""
import os
from pathlib import Path

import pytest

import agent_usage

COPY = Path(__file__).resolve().parents[1] / "hooks" / "agent_usage.py"


def test_copy_matches_harness_source():
    harness = os.environ.get("ENGINEER_HARNESS_DIR")
    if not harness:
        pytest.skip("ENGINEER_HARNESS_DIR not set")
    source = Path(harness) / "harness_core" / "agent_usage.py"
    if not source.is_file():
        pytest.skip(f"no harness source at {source}")
    normalize = lambda b: b.replace(b"\r\n", b"\n")  # noqa: E731
    assert normalize(COPY.read_bytes()) == normalize(source.read_bytes()), (
        "hooks/agent_usage.py drifted from the harness copy: edit the harness file and run sync-usage"
    )


def test_copy_is_stdlib_only():
    # The hook runs under a bare system Python: no third-party top-level imports allowed.
    allowed = {"json", "os", "sqlite3", "datetime", "pathlib", "__future__"}
    for line in COPY.read_text(encoding="utf-8").splitlines():
        stripped = line.strip()
        if line.startswith(("import ", "from ")):
            module = stripped.split()[1].split(".")[0]
            assert module in allowed, f"non-stdlib top-level import: {stripped}"
    assert agent_usage.SCHEMA_VERSION >= 1