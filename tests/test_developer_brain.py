from pathlib import Path
import json
import pytest
from companion.brain import knowledge, memory, persona


@pytest.fixture
def isolated_db(tmp_path):
    test_db = tmp_path / "test_brain.db"
    memory.init_db(test_db)
    return test_db


def test_architecture_ideas_crud(isolated_db):
    idea_id = memory.save_architecture_idea(
        title="Event Bus Architecture",
        concept="Decoupled in-memory pub-sub event bus",
        implementation_plan="1. Define Event dataclass\n2. Subscribe listeners\n3. Publish events",
        source_file="companion/events.py",
        status="idea",
        db_path=isolated_db,
    )
    assert idea_id > 0

    ideas = memory.get_architecture_ideas(db_path=isolated_db)
    assert len(ideas) == 1
    assert ideas[0]["title"] == "Event Bus Architecture"
    assert ideas[0]["status"] == "idea"

    # Update status to in_progress
    assert memory.update_architecture_idea_status(idea_id, "in_progress", db_path=isolated_db) is True
    ideas_prog = memory.get_architecture_ideas(status="in_progress", db_path=isolated_db)
    assert len(ideas_prog) == 1
    assert ideas_prog[0]["status"] == "in_progress"

    # Delete idea
    assert memory.delete_architecture_idea(idea_id, db_path=isolated_db) is True
    assert len(memory.get_architecture_ideas(db_path=isolated_db)) == 0


def test_code_snippets_crud(isolated_db):
    snip_id = memory.save_code_snippet(
        title="Atomic JSON File Writer",
        language="python",
        code="def write_atomic(path, data):\n    # atomic rename\n    pass",
        explanation="Prevents corrupt reads during concurrent hook events",
        tags="io, concurrency",
        db_path=isolated_db,
    )
    assert snip_id > 0

    snippets = memory.get_code_snippets(db_path=isolated_db)
    assert len(snippets) == 1
    assert snippets[0]["title"] == "Atomic JSON File Writer"
    assert "concurrency" in snippets[0]["tags"]

    # Filter by tag
    assert len(memory.get_code_snippets(tag="io", db_path=isolated_db)) == 1
    assert len(memory.get_code_snippets(tag="nonexistent", db_path=isolated_db)) == 0

    # Delete snippet
    assert memory.delete_code_snippet(snip_id, db_path=isolated_db) is True
    assert len(memory.get_code_snippets(db_path=isolated_db)) == 0


def test_developer_notes_crud(isolated_db):
    note_id = memory.save_developer_note(
        title="CAP Theorem & Pacelc",
        content="In a partition, choose consistency or availability; else choose latency or consistency.",
        tags="system-design, distributed",
        source="cli",
        db_path=isolated_db,
    )
    assert note_id > 0

    notes = memory.get_developer_notes(db_path=isolated_db)
    assert len(notes) == 1
    assert notes[0]["title"] == "CAP Theorem & Pacelc"
    assert "distributed" in notes[0]["tags"]

    assert len(memory.get_developer_notes(tag="system-design", db_path=isolated_db)) == 1
    assert len(memory.get_developer_notes(tag="missing", db_path=isolated_db)) == 0

    assert memory.delete_developer_note(note_id, db_path=isolated_db) is True
    assert len(memory.get_developer_notes(db_path=isolated_db)) == 0


def test_excalidraw_and_markdown_knowledge_bridge(isolated_db, tmp_path):
    excalidraw_file = tmp_path / "excalidraw-storage.json"
    excalidraw_file.write_text(
        json.dumps({
            "activePageId": "page-swe",
            "folders": [{"id": "folder-1", "name": "AI Notes", "isCollapsed": False}],
            "pages": [
                {
                    "id": "page-swe",
                    "name": "SWE",
                    "folderId": None,
                    "updatedAt": 1795000000000,
                    "elements": [
                        {
                            "id": "el-1",
                            "type": "text",
                            "x": 100,
                            "y": 100,
                            "isDeleted": False,
                            "text": "Consistent hashing uses a virtual ring to minimize key remapping when nodes join or leave.",
                        },
                        {
                            "id": "el-deleted",
                            "type": "text",
                            "x": 100,
                            "y": 200,
                            "isDeleted": True,
                            "text": "Deleted note that should never appear",
                        },
                    ],
                }
            ],
        }),
        encoding="utf-8",
    )

    # 1. List notebooks and read SWE page
    nb = knowledge.list_excalidraw_notebooks(storage_path=excalidraw_file)
    assert nb["available"] is True
    assert nb["active_page_name"] == "SWE"
    assert len(nb["pages"]) == 1
    assert nb["pages"][0]["note_count"] == 1

    swe_page = knowledge.read_excalidraw_page("SWE", storage_path=excalidraw_file)
    assert swe_page is not None
    assert len(swe_page["notes"]) == 1
    assert "Consistent hashing" in swe_page["notes"][0]["text"]

    # 2. Add a new sticky note back to Excalidraw
    add_res = knowledge.add_excalidraw_note(
        content="Bloom filters test set membership with zero false negatives.",
        title="Bloom Filters",
        page_name="SWE",
        storage_path=excalidraw_file,
    )
    assert add_res["ok"] is True
    swe_page_after = knowledge.read_excalidraw_page("SWE", storage_path=excalidraw_file)
    assert swe_page_after["note_count"] == 2

    # 3. Search Excalidraw notes
    ex_hits = knowledge.search_excalidraw_notes("bloom filters", storage_path=excalidraw_file)
    assert len(ex_hits) >= 1
    assert "Bloom filters" in ex_hits[0]["text"]

    # 4. Save and search Markdown (.md) notes
    md_dir = tmp_path / "md_notes"
    md_res = knowledge.save_markdown_note(
        title="Raft Consensus",
        content="Raft elects a leader via randomized election timeouts and replicates log entries.",
        notes_dir=md_dir,
    )
    assert md_res["ok"] is True

    md_hits = knowledge.search_markdown_notes("randomized election", extra_dirs=[md_dir])
    assert len(md_hits) == 1
    assert "Raft" in md_hits[0]["snippet"]

    # 5. Build unified prompt context when user asks a doubt
    memory.save_developer_note(
        title="MVCC Postgres",
        content="Postgres uses MVCC snapshots with xmin and xmax transaction IDs.",
        tags="database",
        db_path=isolated_db,
    )
    ctx = knowledge.build_knowledge_context(
        user_message="Can you check my SWE notes and explain consistent hashing and Raft election?",
        db_path=isolated_db,
        excalidraw_path=excalidraw_file,
        notes_dirs=[md_dir],
    )
    assert "Consistent hashing" in ctx
    assert "Raft" in ctx
    assert "MVCC Postgres" in ctx

    # 6. Casual greetings must not match substrings ('hi' inside 'hashing'/'this')
    greet_ctx = knowledge.build_knowledge_context(
        user_message="hi",
        db_path=isolated_db,
        excalidraw_path=excalidraw_file,
        notes_dirs=[md_dir],
    )
    assert "Consistent hashing" not in greet_ctx
    assert "Raft" not in greet_ctx


# --- Markdown caching -------------------------------------------------------

def test_markdown_search_sees_edits_and_new_notes_despite_cache(tmp_path):
    md_dir = tmp_path / "notes"
    knowledge.save_markdown_note("Queues", "Kafka partitions preserve order per key.", notes_dir=md_dir)
    assert len(knowledge.search_markdown_notes("kafka partitions", extra_dirs=[md_dir])) == 1

    # Edited content (new size) must be re-read rather than served stale
    note = md_dir / "queues.md"
    note.write_text("# Queues\n\nRabbitMQ uses exchanges and bindings.\n", encoding="utf-8")
    assert knowledge.search_markdown_notes("kafka partitions", extra_dirs=[md_dir]) == []
    assert len(knowledge.search_markdown_notes("rabbitmq exchanges", extra_dirs=[md_dir])) == 1

    # A newly saved note invalidates the cached directory listing
    knowledge.save_markdown_note("Caches", "Redis eviction uses LRU approximations.", notes_dir=md_dir)
    assert len(knowledge.search_markdown_notes("redis eviction", extra_dirs=[md_dir])) == 1


# --- Notion caching & parallel fetch ----------------------------------------

class _FakeResponse:
    def __init__(self, payload):
        self._body = json.dumps(payload).encode("utf-8")

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


def test_notion_search_is_cached_and_fetches_pages(monkeypatch):
    calls = []

    def fake_urlopen(req, timeout=None):
        calls.append(req.full_url)
        if req.full_url.endswith("/v1/search"):
            return _FakeResponse({"results": [
                {"id": "p1", "url": "u1", "properties": {"Name": {"type": "title", "title": [{"plain_text": "Raft"}]}}},
                {"id": "p2", "url": "u2", "properties": {}},
            ]})
        pid = req.full_url.split("/blocks/")[1].split("/")[0]
        return _FakeResponse({"results": [
            {"type": "paragraph", "paragraph": {"rich_text": [{"plain_text": f"body of {pid}"}]}},
        ]})

    monkeypatch.setattr(knowledge.urllib.request, "urlopen", fake_urlopen)
    knowledge._NOTION_CACHE.clear()

    first = knowledge.search_notion_notes("raft election", token="tok-cache-test")
    assert [r["title"] for r in first] == ["Raft", "Untitled Notion Page"]
    assert first[0]["text"] == "body of p1"
    assert len(calls) == 3

    second = knowledge.search_notion_notes("raft election", token="tok-cache-test")
    assert second == first
    assert len(calls) == 3  # served from cache, no new HTTP calls


def test_notion_failure_is_cached_as_empty(monkeypatch):
    calls = []

    def failing_urlopen(req, timeout=None):
        calls.append(1)
        raise knowledge.urllib.error.URLError("offline")

    monkeypatch.setattr(knowledge.urllib.request, "urlopen", failing_urlopen)
    knowledge._NOTION_CACHE.clear()

    assert knowledge.search_notion_notes("raft", token="tok-fail-test") == []
    assert knowledge.search_notion_notes("raft", token="tok-fail-test") == []
    assert len(calls) == 1


def test_scan_started_before_save_does_not_cache_stale_listing(tmp_path, monkeypatch):
    md_dir = tmp_path / "notes"
    md_dir.mkdir()
    real_scan = knowledge._scan_markdown_notes

    def scan_then_save(roots, max_files):
        files = real_scan(roots, max_files)
        # A save lands while this (pre-save) scan is still in flight
        knowledge.save_markdown_note("Late", "Vector clocks order events.", notes_dir=md_dir)
        return files

    monkeypatch.setattr(knowledge, "_scan_markdown_notes", scan_then_save)
    assert knowledge.list_markdown_notes(extra_dirs=[md_dir]) == []
    monkeypatch.setattr(knowledge, "_scan_markdown_notes", real_scan)

    assert len(knowledge.search_markdown_notes("vector clocks", extra_dirs=[md_dir])) == 1
