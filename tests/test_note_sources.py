import json
import os
import time

import pytest

from companion.brain import knowledge, note_sources


def _write(path, text):
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def _fake_machine(tmp_path):
    """Builds an APPDATA + home layout with all three note tools installed."""
    home = tmp_path / "home"
    appdata = tmp_path / "appdata"
    vault = tmp_path / "vault"
    _write(vault / "Coding Brain" / "Bugs" / "raft.md", "# Raft leader election\n\nRandomized timeouts.")
    _write(vault / ".obsidian" / "workspace.md", "# internal obsidian state")
    _write(appdata / "obsidian" / "obsidian.json", json.dumps({"vaults": {"v1": {"path": str(vault)}}}))

    mem = home / ".claude" / "projects" / "C--Users-me-Desktop-widget" / "memory"
    _write(mem / "MEMORY.md", "- [Hook gotcha](hook.md) - index line")
    _write(mem / "hook.md", "---\nname: hook-gotcha\ndescription: x\n---\n\nStop and PostToolUse land out of order.")

    brain = home / ".gemini" / "antigravity" / "brain" / "conv-1"
    _write(brain / "implementation_plan.md", "# Bloom filter cache plan\n\nUse a bloom filter before disk.")
    _write(brain / "log.txt", "bloom filter debug log")
    _write(brain / "scratch" / "deep.md", "# deep scratch bloom filter")
    return home, appdata


def test_discovers_all_three_tools_with_labels(tmp_path):
    home, appdata = _fake_machine(tmp_path)
    cfg = tmp_path / "config.json"

    sources = note_sources.discover_note_sources(config_path=cfg, home=home, appdata=appdata)

    assert [s["label"] for s in sources] == ["Obsidian", "Claude memory (widget)", "Antigravity"]
    assert all(s["extensions"] == (".md",) for s in sources)


def test_sources_can_be_switched_off_in_config(tmp_path):
    home, appdata = _fake_machine(tmp_path)
    cfg = _write(tmp_path / "config.json", json.dumps({"knowledge_sources": {"antigravity": False, "obsidian": False}}))

    sources = note_sources.discover_note_sources(config_path=cfg, home=home, appdata=appdata)

    assert [s["label"] for s in sources] == ["Claude memory (widget)"]


def test_missing_tools_are_skipped_quietly(tmp_path):
    assert note_sources.discover_note_sources(
        config_path=tmp_path / "none.json", home=tmp_path / "nohome", appdata=tmp_path / "noappdata",
    ) == []


def test_scan_respects_per_source_extensions_depth_and_skips(tmp_path, monkeypatch):
    home, appdata = _fake_machine(tmp_path)
    sources = note_sources.discover_note_sources(config_path=tmp_path / "c.json", home=home, appdata=appdata)
    monkeypatch.setattr(knowledge, "get_note_sources", lambda extra_dirs=None: sources)

    names = sorted(f["name"] for f in knowledge.list_markdown_notes(max_files=100))

    # log.txt (Antigravity is .md-only), scratch/deep.md (too deep), MEMORY.md (index)
    # and .obsidian/ (hidden) are all excluded
    assert names == ["hook.md", "implementation_plan.md", "raft.md"]


def test_search_uses_heading_and_frontmatter_titles_with_labels(tmp_path, monkeypatch):
    home, appdata = _fake_machine(tmp_path)
    sources = note_sources.discover_note_sources(config_path=tmp_path / "c.json", home=home, appdata=appdata)
    monkeypatch.setattr(knowledge, "get_note_sources", lambda extra_dirs=None: sources)

    bloom = knowledge.search_markdown_notes("bloom filter cache")
    assert bloom[0]["label"] == "Antigravity"
    assert bloom[0]["title"] == "Bloom filter cache plan"

    hook = knowledge.search_markdown_notes("posttooluse order")
    assert hook[0]["title"] == "hook-gotcha"
    assert "name:" not in hook[0]["snippet"]  # frontmatter stripped from the snippet


def test_oversized_files_are_skipped(tmp_path):
    notes = tmp_path / "notes"
    _write(notes / "huge.md", "zebra " * (note_sources.MAX_NOTE_FILE_BYTES // 5))
    _write(notes / "small.md", "zebra stripes")

    hits = knowledge.search_markdown_notes("zebra", extra_dirs=[notes])

    assert [h["file_name"] for h in hits] == ["small.md"]


def test_long_documents_are_damped_against_focused_notes(tmp_path):
    notes = tmp_path / "notes"
    filler = "unrelated words about many topics " * 3000
    _write(notes / "a_long.md", f"# Curriculum\n\nkafka consumer offsets {filler}")
    _write(notes / "b_short.md", "# Queue notes\n\nkafka consumer offsets are committed per group")

    hits = knowledge.search_markdown_notes("kafka consumer offsets", extra_dirs=[notes])

    assert hits[0]["file_name"] == "b_short.md"


def test_newer_note_wins_a_tie(tmp_path):
    notes = tmp_path / "notes"
    old = _write(notes / "old.md", "consensus protocol notes")
    _write(notes / "new.md", "consensus protocol notes")
    year_ago = time.time() - 365 * note_sources.SECONDS_PER_DAY
    os.utime(old, (year_ago, year_ago))

    hits = knowledge.search_markdown_notes("consensus protocol", extra_dirs=[notes])

    assert [h["file_name"] for h in hits] == ["new.md", "old.md"]
    assert hits[0]["score"] > hits[1]["score"]


def test_to_epoch_handles_every_source_format():
    assert note_sources.to_epoch(1795000000000) == 1795000000.0          # Excalidraw ms
    assert note_sources.to_epoch(1795000000.5) == 1795000000.5           # file mtime
    assert note_sources.to_epoch("2026-01-01 00:00:00") == note_sources.to_epoch("2026-01-01T00:00:00Z")
    assert note_sources.to_epoch("2022-03-01T19:05:00.000Z") is not None  # Notion
    for bad in (None, "", "not a date", 0, -5):
        assert note_sources.to_epoch(bad) is None


def test_recency_bonus_tiers():
    now = 2_000_000_000.0
    day = note_sources.SECONDS_PER_DAY
    assert note_sources.recency_bonus(now - 2 * day, now=now) == 3
    assert note_sources.recency_bonus(now - 20 * day, now=now) == 2
    assert note_sources.recency_bonus(now - 60 * day, now=now) == 1
    assert note_sources.recency_bonus(now - 400 * day, now=now) == 0
    assert note_sources.recency_bonus(None, now=now) == 0


def test_merged_ranking_puts_best_hit_first_across_sources():
    results = {
        "excalidraw": [
            {"page_id": "p1", "page_name": "DEV", "folder_name": None, "text": "weak canvas hit", "score": 3},
            {"page_id": "dumped", "page_name": "SWE", "folder_name": None, "text": "already shown", "score": 99},
        ],
        "sqlite": [],
        "markdown": [{
            "label": "Obsidian", "title": "Raft", "file_name": "raft.md", "folder": "Bugs",
            "snippet": "strong vault hit", "score": 12, "updated_at": None,
        }],
        "notion": [{"title": "Roadmap", "text": "notion hit", "updated_at": "2026-11-29T10:00:00.000Z"}],
    }

    lines = knowledge._rank_hits(results, skip_excalidraw_page_id="dumped")

    assert "[Obsidian: Raft]" in lines[0]
    assert "[Notion: Roadmap] (2026-11-29)" in lines[1]
    assert "Excalidraw: DEV" in lines[2]
    assert not any("already shown" in line for line in lines)


def test_empty_knowledge_returns_nothing(tmp_path):
    from companion.brain import memory

    db = tmp_path / "empty.db"
    memory.init_db(db)
    ctx = knowledge.build_knowledge_context(
        user_message="", db_path=db, excalidraw_path=tmp_path / "none.json", notes_dirs=[tmp_path / "notes"],
    )
    assert ctx == ""


def test_file_cap_keeps_newest_notes(tmp_path, monkeypatch):
    notes = tmp_path / "notes"
    old_a = _write(notes / "a.md", "raft notes")
    old_b = _write(notes / "b.md", "raft notes")
    _write(notes / "z_newest.md", "raft notes")
    year_ago = time.time() - 400 * note_sources.SECONDS_PER_DAY
    for p in (old_a, old_b):
        os.utime(p, (year_ago, year_ago))
    monkeypatch.setattr(knowledge, "MARKDOWN_SEARCH_MAX_FILES", 2)

    hits = knowledge.search_markdown_notes("raft", extra_dirs=[notes])

    assert "z_newest.md" in [h["file_name"] for h in hits]


def test_obsidian_drawing_files_are_skipped(tmp_path):
    notes = tmp_path / "notes"
    _write(notes / "flow.excalidraw.md", "compressed-json drawing raft")
    _write(notes / "raft.md", "raft notes")

    names = [h["file_name"] for h in knowledge.search_markdown_notes("raft", extra_dirs=[notes])]

    assert names == ["raft.md"]


def test_malformed_obsidian_registry_is_ignored(tmp_path):
    for payload in ('{"vaults": {"v": "C:/"}}', '{"vaults": []}', '["x"]', '{"vaults": {"v": {"path": 5}}}', "not json"):
        _write(tmp_path / "appdata" / "obsidian" / "obsidian.json", payload)
        sources = note_sources.discover_note_sources(
            config_path=tmp_path / "c.json", home=tmp_path / "nohome", appdata=tmp_path / "appdata",
        )
        assert sources == [], payload


def test_corrupt_timestamps_never_raise():
    for bad in (1e20, float("nan"), float("inf"), True, False):
        assert note_sources.format_day(bad) == ""
        assert note_sources.recency_bonus(bad) == 0


def test_session_summary_folder_is_excluded_from_the_vault_scan(tmp_path, monkeypatch):
    home, appdata = _fake_machine(tmp_path)
    vault = tmp_path / "vault"
    _write(vault / "Rafiq Sessions" / "widget" / "2026-11-30 1015 abcd1234.md", "# widget: a summary\n\nbloom")
    _write(vault / "Custom Folder" / "p" / "n.md", "# custom summary\n\nbloom")
    cfg = _write(tmp_path / "c.json", json.dumps({"session_summaries": {"obsidian_folder": "Custom Folder"}}))

    for config_path, hidden, shown in (
        (tmp_path / "none.json", "2026-11-30 1015 abcd1234.md", "n.md"),
        (cfg, "n.md", "2026-11-30 1015 abcd1234.md"),
    ):
        sources = note_sources.discover_note_sources(config_path=config_path, home=home, appdata=appdata)
        monkeypatch.setattr(knowledge, "get_note_sources", lambda extra_dirs=None, s=sources: s)
        knowledge._MARKDOWN_LISTING_CACHE.clear()
        names = {f["name"] for f in knowledge.list_markdown_notes(max_files=100)}
        assert hidden not in names
        assert shown in names and "raft.md" in names


def test_summary_folder_config_cannot_escape_the_vault():
    cfg = {"session_summaries": {"obsidian_folder": "../..\\outside/<x>"}}
    path = note_sources.summaries_dir("V", cfg)
    assert path.parts == ("V", "outside", "x")


@pytest.fixture(autouse=True)
def _pin_scan_config(tmp_path_factory, monkeypatch):
    """The scanner reads config.json and %APPDATA%'s Obsidian registry to find
    the summaries folder; keep that off the real machine unless a test opts in."""
    isolated = tmp_path_factory.mktemp("nothing")
    monkeypatch.setattr(note_sources.user_config, "CONFIG_FILE", isolated / "no-config.json")
    monkeypatch.setenv("APPDATA", str(isolated / "no-appdata"))
    knowledge._MARKDOWN_LISTING_CACHE.clear()


def _summary_vault(tmp_path):
    home, appdata = _fake_machine(tmp_path)
    vault = tmp_path / "vault"
    _write(vault / "Rafiq Sessions" / "widget" / "2026-11-30 1015 abcd1234.md", "# widget: a summary\n\nbloom")
    return home, appdata, vault


def test_summaries_are_hidden_when_the_vault_is_also_a_plain_notes_dir(tmp_path, monkeypatch):
    _, appdata, vault = _summary_vault(tmp_path)
    monkeypatch.setenv("APPDATA", str(appdata))

    names = {f["name"] for f in knowledge.list_markdown_notes(extra_dirs=[vault], max_files=100)}

    assert "raft.md" in names and "2026-11-30 1015 abcd1234.md" not in names


def test_summaries_are_hidden_when_a_workspace_root_contains_the_vault(tmp_path, monkeypatch):
    _, appdata, _ = _summary_vault(tmp_path)
    monkeypatch.setenv("APPDATA", str(appdata))
    sources = [note_sources.make_source(tmp_path, "Workspace", 4, dedicated=True)]
    monkeypatch.setattr(knowledge, "get_note_sources", lambda extra_dirs=None: sources)

    names = {f["name"] for f in knowledge.list_markdown_notes(max_files=100)}

    assert "raft.md" in names and "2026-11-30 1015 abcd1234.md" not in names


def test_summaries_are_hidden_for_a_configured_vault_inside_a_registered_vault(tmp_path, monkeypatch):
    home, appdata, vault = _summary_vault(tmp_path)
    inner = vault / "Sub"
    _write(inner / "Rafiq Sessions" / "p" / "inner-summary.md", "# inner\n\nbloom")
    cfg = _write(tmp_path / "cfg.json", json.dumps({"session_summaries": {"obsidian_vault": str(inner)}}))
    monkeypatch.setenv("APPDATA", str(appdata))
    monkeypatch.setattr(note_sources.user_config, "CONFIG_FILE", cfg)
    sources = note_sources.discover_note_sources(config_path=cfg, home=home, appdata=appdata)
    monkeypatch.setattr(knowledge, "get_note_sources", lambda extra_dirs=None: sources)

    names = {f["name"] for f in knowledge.list_markdown_notes(max_files=100)}

    assert "raft.md" in names
    assert "inner-summary.md" not in names and "2026-11-30 1015 abcd1234.md" not in names
