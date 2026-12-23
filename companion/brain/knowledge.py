"""Unified Notes & Knowledge Hub for Rafiq.

Bridges four note sources into Rafiq's local brain so he can read, search,
and clear doubts across:
1. Excalidraw Notes (local excalidraw-storage.json / excalidraw-notes MCP)
2. Local Markdown & text files (.md / .txt in companion/data/notes/ & workspaces)
3. Notion pages & blocks (via Notion API / MCP token when configured)
4. Rafiq SQLite Developer Brain (developer_notes, architecture_ideas,
   code_snippets, work_journals, and user_facts in developer_profile.db)
"""

import json
import os
from pathlib import Path
import re
import secrets
import threading
import time
from concurrent.futures import ThreadPoolExecutor
import urllib.error
import urllib.request

from companion import config as user_config
from companion.brain import memory, note_sources

DEFAULT_NOTES_DIR = memory.DATA_DIR / "notes"

_STOP_WORDS = frozenset({
    "a", "about", "all", "also", "am", "an", "and", "any", "are", "as", "ask",
    "asked", "at", "rafiq", "be", "been", "but", "by", "bye", "can", "canvas",
    "check", "clear", "code", "cool", "could", "did", "do", "does", "doing",
    "done", "doubt", "doubts", "excalidraw", "explain", "file", "files", "fine",
    "folder", "for", "from", "get", "give", "going", "good", "got", "great",
    "had", "has", "have", "hello", "help", "here", "hey", "hi", "how", "i",
    "if", "in", "into", "is", "it", "its", "just", "know", "like", "look",
    "make", "md", "me", "meaning", "means", "more", "much", "my", "nah", "need",
    "nice", "no", "note", "notebook", "notebooks", "notes", "notion", "now",
    "of", "ok", "okay", "on", "one", "or", "our", "out", "page", "pages",
    "please", "read", "really", "right", "say", "says", "see", "show", "so",
    "some", "sup", "sure", "tell", "than", "thank", "thanks", "that", "the",
    "their", "them", "then", "there", "these", "they", "thing", "things",
    "this", "thx", "to", "today", "tonight", "too", "understand", "up", "us",
    "use", "using", "very", "was", "we", "well", "what", "when", "where",
    "which", "who", "why", "will", "with", "would", "write", "written", "wrote",
    "yeah", "yep", "yes", "yo", "you", "your",
})


def _keyword_in_text(kw, text_lower):
    """Word-boundary match for short tokens (<=3 chars) so 'hi'/'ai'/'go'
    don't match inside unrelated words like 'this', 'wait', or 'good'."""
    if len(kw) <= 3:
        return bool(re.search(r"\b" + re.escape(kw) + r"\b", text_lower))
    return kw in text_lower

_SKIP_DIRS = frozenset({
    ".git", ".hg", ".svn", ".venv", "venv", "env", "node_modules", "__pycache__",
    ".pytest_cache", ".mypy_cache", ".ruff_cache", "dist", "build", ".next",
    ".nuxt", "target", "coverage", ".idea", ".vscode",
})

_COLOR_THEMES = {
    "yellow": {"bg": "#fff3bf", "stroke": "#f08c00", "text": "#1e1e1e"},
    "blue": {"bg": "#d0ebff", "stroke": "#1971c2", "text": "#1e1e1e"},
    "green": {"bg": "#d3f9d8", "stroke": "#2f9e44", "text": "#1e1e1e"},
    "pink": {"bg": "#fcc2d7", "stroke": "#c2255c", "text": "#1e1e1e"},
    "purple": {"bg": "#e5dbff", "stroke": "#6741d9", "text": "#1e1e1e"},
    "orange": {"bg": "#ffe8cc", "stroke": "#e8590c", "text": "#1e1e1e"},
    "gray": {"bg": "#f1f3f5", "stroke": "#495057", "text": "#1e1e1e"},
    "white": {"bg": "#ffffff", "stroke": "#1e1e1e", "text": "#1e1e1e"},
}

# In-memory cache for parsed Excalidraw pages keyed by (path_str, mtime_ns)
# so 27MB storage files with embedded images are only parsed when modified.
_EXCALIDRAW_CACHE = {"key": None, "data": None}

# build_knowledge_context() runs on every chat message. Without these caches each
# message re-walked every notes/workspace directory, re-read up to 80 files, and
# made up to 4 sequential Notion calls (~14s worst case before Rafiq replied).
MARKDOWN_LISTING_TTL_SECONDS = 30.0
NOTION_CACHE_TTL_SECONDS = 60.0
NOTION_TIMEOUT_SECONDS = 2.5
NOTION_CACHE_MAX_ENTRIES = 64
_MARKDOWN_LISTING_CACHE = {}   # (roots tuple, max_files) -> (expires_at, files)
_MARKDOWN_CONTENT_CACHE = {}   # path str -> (mtime_ns, size, content)
_NOTION_CACHE = {}             # (token, search_term, limit) -> (expires_at, results)
# Sized for every source together: ~100 Obsidian + ~130 Claude memory +
# ~130 Antigravity files plus workspace docs.
MARKDOWN_CONTENT_CACHE_MAX_ENTRIES = 1024
MARKDOWN_SEARCH_MAX_FILES = 800
_CACHE_LOCK = threading.Lock()
# Bumped by save_markdown_note(). A scan that started before a save must not
# store its (pre-save) listing, or the new note stays invisible for the full TTL.
_MARKDOWN_GENERATION = {"value": 0}


def extract_keywords(query):
    """Extracts meaningful search tokens from a natural-language question."""
    if not query:
        return []
    tokens = re.findall(r"[a-zA-Z0-9_+#.-]{2,}", str(query).lower())
    keywords = []
    seen = set()
    for tok in tokens:
        clean = tok.strip(".-_")
        if len(clean) >= 2 and clean not in _STOP_WORDS and clean not in seen:
            seen.add(clean)
            keywords.append(clean)
    return keywords


# =============================================================================
# 1. EXCALIDRAW NOTES (excalidraw-notes MCP / excalidraw-storage.json)
# =============================================================================

def get_excalidraw_storage_path(config_path=None):
    """Resolves the local Excalidraw storage file path.

    Precedence:
    1. RAFIQ_EXCALIDRAW_PATH environment variable
    2. excalidraw_path in companion/data/config.json
    3. %APPDATA%/local-excalidraw/excalidraw-storage.json
    """
    env_path = os.environ.get("RAFIQ_EXCALIDRAW_PATH", "").strip()
    if env_path:
        return Path(env_path).expanduser()

    cfg = user_config.load_raw_config(config_path)
    cfg_path = str(cfg.get("excalidraw_path") or "").strip()
    if cfg_path:
        return Path(cfg_path).expanduser()

    appdata = os.environ.get("APPDATA", "")
    if appdata:
        return Path(appdata) / "local-excalidraw" / "excalidraw-storage.json"
    return Path.home() / "AppData" / "Roaming" / "local-excalidraw" / "excalidraw-storage.json"


def _parse_excalidraw_storage(path):
    """Loads and indexes folders, pages, and non-deleted text notes from excalidraw-storage.json."""
    raw = json.loads(path.read_text(encoding="utf-8"))
    active_page_id = raw.get("activePageId") or ""
    folders_raw = raw.get("folders") or []
    pages_raw = raw.get("pages") or []

    folder_map = {}
    folders = []
    for f in folders_raw:
        if not isinstance(f, dict):
            continue
        fid = str(f.get("id") or "")
        fname = str(f.get("name") or "Folder")
        if fid:
            folder_map[fid] = fname
            folders.append({"id": fid, "name": fname})

    pages = []
    active_page_name = ""
    for pg in pages_raw:
        if not isinstance(pg, dict):
            continue
        pid = str(pg.get("id") or "")
        pname = str(pg.get("name") or "Untitled")
        fid = pg.get("folderId")
        fname = folder_map.get(fid) if fid else None
        is_active = pid == active_page_id
        if is_active:
            active_page_name = pname

        elements = pg.get("elements") or []
        text_notes = []
        for el in elements:
            if not isinstance(el, dict) or el.get("isDeleted"):
                continue
            if el.get("type") == "text":
                txt = str(el.get("originalText") or el.get("text") or "").strip()
                if txt:
                    text_notes.append({
                        "id": str(el.get("id") or ""),
                        "text": txt,
                        "x": float(el.get("x") or 0.0),
                        "y": float(el.get("y") or 0.0),
                        "container_id": el.get("containerId"),
                        # Per-element edit time (epoch ms); older files only have the page's
                        "updated": el.get("updated") or pg.get("updatedAt"),
                    })

        # Sort in visual reading order (top-to-bottom bands of 50px, then left-to-right)
        text_notes.sort(key=lambda n: (round(n["y"] / 50.0), round(n["x"] / 50.0)))

        pages.append({
            "id": pid,
            "name": pname,
            "folder_id": fid,
            "folder_name": fname,
            "is_active": is_active,
            "is_scratchpad": bool(pg.get("isScratchpad")),
            "element_count": len([e for e in elements if isinstance(e, dict) and not e.get("isDeleted")]),
            "note_count": len(text_notes),
            "updated_at": pg.get("updatedAt"),
            "notes": text_notes,
        })

    return {
        "available": True,
        "path": str(path),
        "active_page_id": active_page_id,
        "active_page_name": active_page_name,
        "folders": folders,
        "pages": pages,
    }


def _get_excalidraw_index(storage_path=None):
    """Returns the mtime-cached Excalidraw index, re-parsing only when the file changes."""
    path = Path(storage_path) if storage_path is not None else get_excalidraw_storage_path()
    if not path.exists() or not path.is_file():
        return {
            "available": False,
            "path": str(path),
            "active_page_id": "",
            "active_page_name": "",
            "folders": [],
            "pages": [],
        }

    try:
        mtime_ns = path.stat().st_mtime_ns
        cache_key = (str(path.resolve()), mtime_ns)
        if _EXCALIDRAW_CACHE["key"] == cache_key and _EXCALIDRAW_CACHE["data"] is not None:
            return _EXCALIDRAW_CACHE["data"]

        parsed = _parse_excalidraw_storage(path)
        _EXCALIDRAW_CACHE["key"] = cache_key
        _EXCALIDRAW_CACHE["data"] = parsed
        return parsed
    except Exception as e:
        return {
            "available": False,
            "path": str(path),
            "error": str(e),
            "active_page_id": "",
            "active_page_name": "",
            "folders": [],
            "pages": [],
        }


def list_excalidraw_notebooks(storage_path=None):
    """Lists all folders and pages in the local Excalidraw notes app (without heavy note bodies)."""
    idx = _get_excalidraw_index(storage_path=storage_path)
    if not idx.get("available"):
        return idx

    summary_pages = []
    for pg in idx.get("pages", []):
        notes = pg.get("notes", [])
        preview = "; ".join(n["text"].replace("\n", " ")[:60] for n in notes[:3])
        summary_pages.append({
            "id": pg["id"],
            "name": pg["name"],
            "folder_id": pg["folder_id"],
            "folder_name": pg["folder_name"],
            "is_active": pg["is_active"],
            "is_scratchpad": pg["is_scratchpad"],
            "element_count": pg["element_count"],
            "note_count": pg["note_count"],
            "preview": preview,
        })

    return {
        "available": True,
        "path": idx["path"],
        "active_page_id": idx["active_page_id"],
        "active_page_name": idx["active_page_name"],
        "folders": idx["folders"],
        "pages": summary_pages,
    }


def read_excalidraw_page(page_query="active", folder_name=None, storage_path=None):
    """Reads all text notes from a specific Excalidraw page by name, ID, or 'active'."""
    idx = _get_excalidraw_index(storage_path=storage_path)
    if not idx.get("available"):
        return None

    pages = idx.get("pages", [])
    if not pages:
        return None

    q = str(page_query or "active").strip().lower()
    folder_q = str(folder_name or "").strip().lower()

    candidates = pages
    if folder_q:
        filtered = [p for p in pages if (p.get("folder_name") or "").lower() == folder_q]
        if filtered:
            candidates = filtered

    if q in ("active", "current", ""):
        for p in candidates:
            if p.get("is_active"):
                return p
        return candidates[0]

    # 1. Exact ID or exact name match
    for p in candidates:
        if p["id"].lower() == q or p["name"].lower() == q:
            return p

    # 2. Substring match on page name
    for p in candidates:
        if q in p["name"].lower() or p["name"].lower() in q:
            return p

    return None


def search_excalidraw_notes(query, folder_name=None, limit=12, storage_path=None):
    """Searches for matching text notes across all Excalidraw pages and folders."""
    idx = _get_excalidraw_index(storage_path=storage_path)
    if not idx.get("available"):
        return []

    raw_q = str(query or "").strip().lower()
    keywords = extract_keywords(query)
    if not keywords:
        return []

    folder_q = str(folder_name or "").strip().lower()
    matches = []

    for pg in idx.get("pages", []):
        p_folder = pg.get("folder_name") or ""
        if folder_q and p_folder.lower() != folder_q:
            continue

        p_name_lower = pg["name"].lower()
        p_folder_lower = p_folder.lower()

        for note in pg.get("notes", []):
            txt = note["text"]
            txt_lower = txt.lower()
            score = 0

            if raw_q and len(raw_q) >= 4 and raw_q in txt_lower:
                score += 5
            if raw_q and len(raw_q) >= 3 and (raw_q in p_name_lower or raw_q in p_folder_lower):
                score += 3

            for kw in keywords:
                if _keyword_in_text(kw, txt_lower):
                    score += 2
                if _keyword_in_text(kw, p_name_lower) or _keyword_in_text(kw, p_folder_lower):
                    score += 1

            if score > 0:
                matches.append({
                    "source": "excalidraw",
                    "page_id": pg["id"],
                    "page_name": pg["name"],
                    "folder_name": pg.get("folder_name"),
                    "note_id": note["id"],
                    "text": txt,
                    "updated_at": note.get("updated"),
                    "score": score + note_sources.recency_bonus(note.get("updated")),
                })

    matches.sort(key=lambda m: m["score"], reverse=True)
    return matches[:limit]


def add_excalidraw_note(
    content,
    title="",
    page_name="General Notes",
    folder_name="AI Notes",
    color="yellow",
    storage_path=None,
):
    """Adds a visually formatted sticky-note card to a local Excalidraw page.

    Uses atomic temp-file replacement so the Excalidraw desktop app never reads
    a half-written file. Creates the target folder and page if they do not exist.
    """
    path = Path(storage_path) if storage_path is not None else get_excalidraw_storage_path()
    text_body = str(content or "").strip()
    if not text_body:
        return {"ok": False, "error": "Note content cannot be empty."}

    full_text = f"{title.strip()}\n\n{text_body}" if str(title or "").strip() else text_body
    theme = _COLOR_THEMES.get(str(color or "yellow").lower(), _COLOR_THEMES["yellow"])
    now_ms = int(time.time() * 1000)

    if path.exists():
        try:
            raw = json.loads(path.read_text(encoding="utf-8"))
        except Exception as e:
            return {"ok": False, "error": f"Could not parse Excalidraw storage: {e}"}
    else:
        path.parent.mkdir(parents=True, exist_ok=True)
        raw = {"activePageId": "", "folders": [], "pages": []}

    folders = raw.setdefault("folders", [])
    pages = raw.setdefault("pages", [])

    # Resolve target page first by name
    target_page = None
    target_name_lower = str(page_name or "General Notes").strip().lower()
    for pg in pages:
        if isinstance(pg, dict) and str(pg.get("name") or "").strip().lower() == target_name_lower:
            target_page = pg
            break

    # If page does not exist, resolve or create target folder and create the page
    if target_page is None:
        target_folder_id = None
        if folder_name:
            fname_lower = str(folder_name).strip().lower()
            for f in folders:
                if isinstance(f, dict) and str(f.get("name") or "").strip().lower() == fname_lower:
                    target_folder_id = f.get("id")
                    break
            if not target_folder_id:
                target_folder_id = f"folder-{now_ms}-{secrets.randbelow(900) + 100}"
                folders.append({
                    "id": target_folder_id,
                    "name": str(folder_name).strip(),
                    "isCollapsed": False,
                })

        new_page_id = f"page-{now_ms}-{secrets.randbelow(900) + 100}"
        target_page = {
            "id": new_page_id,
            "name": str(page_name or "General Notes").strip(),
            "folderId": target_folder_id,
            "isScratchpad": False,
            "updatedAt": now_ms,
            "elements": [],
        }
        pages.append(target_page)
        if not raw.get("activePageId"):
            raw["activePageId"] = new_page_id

    elements = target_page.setdefault("elements", [])
    active_els = [e for e in elements if isinstance(e, dict) and not e.get("isDeleted")]

    # Calculate non-overlapping placement below existing content
    if active_els:
        min_x = min(float(e.get("x") or 80.0) for e in active_els)
        max_y = max(float(e.get("y") or 80.0) + float(e.get("height") or 120.0) for e in active_els)
        x = max(80.0, min_x)
        y = max_y + 48.0
    else:
        x = 80.0
        y = 80.0

    lines = full_text.splitlines() or [full_text]
    est_lines = sum(max(1, (len(line) // 36) + 1) for line in lines)
    width = 380.0
    height = max(140.0, float(est_lines * 26 + 44))

    rect_id = secrets.token_urlsafe(12)
    text_id = secrets.token_urlsafe(12)

    rect_el = {
        "id": rect_id,
        "type": "rectangle",
        "x": x,
        "y": y,
        "width": width,
        "height": height,
        "angle": 0,
        "strokeColor": theme["stroke"],
        "backgroundColor": theme["bg"],
        "fillStyle": "solid",
        "strokeWidth": 2,
        "strokeStyle": "solid",
        "roughness": 1,
        "opacity": 100,
        "groupIds": [],
        "frameId": None,
        "roundness": {"type": 3},
        "seed": secrets.randbelow(2000000000) + 1,
        "version": 1,
        "versionNonce": secrets.randbelow(2000000000) + 1,
        "isDeleted": False,
        "boundElements": [{"type": "text", "id": text_id}],
        "updated": now_ms,
        "link": None,
        "locked": False,
    }

    text_el = {
        "id": text_id,
        "type": "text",
        "x": x + 16.0,
        "y": y + 16.0,
        "width": width - 32.0,
        "height": height - 32.0,
        "angle": 0,
        "strokeColor": theme["text"],
        "backgroundColor": "transparent",
        "fillStyle": "solid",
        "strokeWidth": 2,
        "strokeStyle": "solid",
        "roughness": 1,
        "opacity": 100,
        "groupIds": [],
        "frameId": None,
        "roundness": None,
        "seed": secrets.randbelow(2000000000) + 1,
        "version": 1,
        "versionNonce": secrets.randbelow(2000000000) + 1,
        "isDeleted": False,
        "boundElements": [],
        "updated": now_ms,
        "link": None,
        "locked": False,
        "text": full_text,
        "originalText": full_text,
        "fontSize": 18,
        "fontFamily": 5,
        "textAlign": "left",
        "verticalAlign": "top",
        "containerId": rect_id,
        "autoResize": True,
        "lineHeight": 1.25,
    }

    elements.append(rect_el)
    elements.append(text_el)
    target_page["updatedAt"] = now_ms

    tmp_path = path.with_suffix(".json.tmp")
    try:
        tmp_path.write_text(json.dumps(raw, ensure_ascii=False), encoding="utf-8")
        os.replace(str(tmp_path), str(path))
        _EXCALIDRAW_CACHE["key"] = None
        return {
            "ok": True,
            "page_id": target_page["id"],
            "page_name": target_page["name"],
            "note_id": text_id,
            "path": str(path),
        }
    except Exception as e:
        if tmp_path.exists():
            try:
                tmp_path.unlink()
            except OSError:
                pass
        return {"ok": False, "error": str(e)}


# =============================================================================
# 2. LOCAL MARKDOWN & TEXT NOTES (.md / .txt)
# =============================================================================

def get_markdown_notes_dirs(config_path=None):
    """Returns directories scanned for local Markdown (.md) and text (.txt) notes.

    Always includes companion/data/notes/ (creating it if missing), plus any
    directories configured via RAFIQ_NOTES_DIRS or config.json ``notes_dirs``,
    plus the user's configured workspace roots.
    """
    DEFAULT_NOTES_DIR.mkdir(parents=True, exist_ok=True)
    dirs = [DEFAULT_NOTES_DIR]
    seen = {DEFAULT_NOTES_DIR.resolve()}

    def _add(p):
        try:
            path_obj = Path(p).expanduser()
            if path_obj.exists() and path_obj.is_dir():
                res = path_obj.resolve()
                if res not in seen:
                    seen.add(res)
                    dirs.append(path_obj)
        except OSError:
            pass

    env_dirs = os.environ.get("RAFIQ_NOTES_DIRS", "").strip()
    if env_dirs:
        for entry in env_dirs.split(os.pathsep):
            entry = entry.strip().strip('"').strip("'")
            if entry:
                _add(entry)

    cfg = user_config.load_raw_config(config_path)
    cfg_dirs = cfg.get("notes_dirs")
    if isinstance(cfg_dirs, list):
        for entry in cfg_dirs:
            if entry:
                _add(str(entry))
    elif isinstance(cfg_dirs, str) and cfg_dirs.strip():
        _add(cfg_dirs.strip())

    for root in user_config.get_workspace_roots(config_path=config_path).values():
        _add(root)

    return dirs


_WORKSPACE_BOILERPLATE = frozenset({
    "requirements.txt", "requirements-dev.txt", "license.txt", "license.md", "cmakelists.txt",
})
_NOTE_DIR_HINTS = ("note", "doc", "study", "wiki", "learn", "knowledge", "spec", "adr")
# Obsidian's Excalidraw plugin stores drawings as compressed blobs in .md files
_EXCALIDRAW_MD_SUFFIX = ".excalidraw.md"


def _collect_md_files_in_dir(
    root_dir,
    is_dedicated_notes_dir=False,
    max_depth=2,
    extensions=(".md", ".txt"),
    skip_names=frozenset(),
    skip_dirs=frozenset(),
):
    """Walks a directory up to max_depth collecting note files.

    skip_dirs are normalized absolute folder paths (note_sources.normalize_dirs)
    that are never entered; file/dir *names* alone can't express "this one
    vault subfolder" without also hiding same-named folders elsewhere.

    Uses os.scandir because its entries carry the file type on Windows; the old
    Path.iterdir() + is_file() walk paid one stat per entry, which is seconds
    once Antigravity's ~50k brain files are in scope.
    """
    found = []

    def _walk(curr_dir, depth):
        try:
            with os.scandir(curr_dir) as it:
                entries = sorted(it, key=lambda e: e.name)
        except OSError:
            return

        for entry in entries:
            name = entry.name
            if name.startswith(".") or name in _SKIP_DIRS:
                continue
            lower_name = name.lower()
            try:
                is_file = entry.is_file()
                is_dir = not is_file and entry.is_dir()
            except OSError:
                continue
            if is_file:
                if not lower_name.endswith(extensions) or lower_name in skip_names:
                    continue
                if not is_dedicated_notes_dir and lower_name in _WORKSPACE_BOILERPLATE:
                    continue
                found.append(Path(entry.path))
            elif is_dir and depth < max_depth:
                if skip_dirs and os.path.normcase(os.path.abspath(entry.path)) in skip_dirs:
                    continue
                # In general workspaces, only descend into project dirs or note/doc folders
                if is_dedicated_notes_dir or depth == 0 or any(k in lower_name for k in _NOTE_DIR_HINTS):
                    _walk(entry.path, depth + 1)

    _walk(str(root_dir), 0)
    return found


def _plain_dir_sources(dirs):
    """Wraps plain directories as scanner roots, keeping the original dedication rule:
    the first root (companion/data/notes) or any '*note*' folder is dedicated."""
    sources = []
    for idx, root in enumerate(dirs):
        root_path = Path(root)
        dedicated = idx == 0 or "note" in root_path.name.lower()
        sources.append(note_sources.make_source(
            root_path, "", 3 if dedicated else 2, dedicated=dedicated,
        ))
    return sources


def get_note_sources(extra_dirs=None):
    """Scanner roots: explicit dirs when given (tests, callers), else everything.

    Discovered tools go right after Rafiq's own notes folder so their files win
    the path de-duplication (and keep their source label) when a workspace root
    such as the Desktop also contains the same vault.
    """
    if extra_dirs is not None:
        return _plain_dir_sources(list(extra_dirs))
    plain = _plain_dir_sources(get_markdown_notes_dirs())
    return plain[:1] + note_sources.discover_note_sources() + plain[1:]


def list_markdown_notes(extra_dirs=None, max_files=60):
    """Lists discovered .md and .txt note files across every note source.

    The directory walk is cached for MARKDOWN_LISTING_TTL_SECONDS; save_markdown_note()
    clears it so a note Rafiq just wrote is searchable on the very next message.
    """
    sources = get_note_sources(extra_dirs)
    cache_key = (tuple((str(s["path"]), s["max_depth"]) for s in sources), max_files)
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _MARKDOWN_LISTING_CACHE.get(cache_key)
        generation = _MARKDOWN_GENERATION["value"]
    if cached is not None and cached[0] > now:
        return [dict(item) for item in cached[1]]

    files = _scan_markdown_notes(sources, max_files)
    with _CACHE_LOCK:
        if _MARKDOWN_GENERATION["value"] == generation:
            _MARKDOWN_LISTING_CACHE[cache_key] = (now + MARKDOWN_LISTING_TTL_SECONDS, files)
    return [dict(item) for item in files]


def _read_note_cached(fpath):
    """Returns a note file's text, re-reading only when its mtime or size changes."""
    stat = fpath.stat()
    key = str(fpath)
    with _CACHE_LOCK:
        cached = _MARKDOWN_CONTENT_CACHE.get(key)
    if cached is not None and cached[0] == stat.st_mtime_ns and cached[1] == stat.st_size:
        return cached[2]
    content = fpath.read_text(encoding="utf-8", errors="ignore")
    with _CACHE_LOCK:
        # Deleted/renamed files never evict themselves; a full reset is cheap
        # because entries are rebuilt from disk on the next read.
        if len(_MARKDOWN_CONTENT_CACHE) >= MARKDOWN_CONTENT_CACHE_MAX_ENTRIES:
            _MARKDOWN_CONTENT_CACHE.clear()
        _MARKDOWN_CONTENT_CACHE[key] = (stat.st_mtime_ns, stat.st_size, content)
    return content


def _scan_markdown_notes(sources, max_files):
    """Walks the note roots and returns file metadata, dedicated sources first."""
    files = []
    seen = set()
    # Session summaries live in developer_notes already; exclude their vault
    # folder from EVERY source (see note_sources.summary_dirs_resolved).
    summary_dirs = note_sources.summary_dirs_resolved()

    for src in sources:
        root_path = src["path"]
        if not root_path.is_dir():
            continue
        found = _collect_md_files_in_dir(
            root_path,
            is_dedicated_notes_dir=src["dedicated"],
            max_depth=src["max_depth"],
            extensions=src["extensions"],
            skip_names=src["skip_names"],
            skip_dirs=src.get("skip_dirs", frozenset()) | summary_dirs,
        )
        for f in found:
            if f.name.lower().endswith(_EXCALIDRAW_MD_SUFFIX):
                continue
            if note_sources.is_under_any(f, summary_dirs):
                continue
            try:
                res = f.resolve()
                if res in seen:
                    continue
                seen.add(res)
                stat = f.stat()
            except OSError:
                continue
            if stat.st_size > note_sources.MAX_NOTE_FILE_BYTES:
                continue
            files.append({
                "path": str(f),
                "name": f.name,
                "title": f.stem.replace("_", " ").replace("-", " "),
                "folder": f.parent.name,
                "label": src["label"],
                "size": stat.st_size,
                "updated_at": stat.st_mtime,
                "is_dedicated": src["dedicated"],
            })

    # Sort before capping: stopping the walk at max_files kept the alphabetically
    # first files and silently dropped the newest notes once a source grew.
    files.sort(key=lambda item: (not item["is_dedicated"], -item["updated_at"]))
    return files[:max_files]


_FRONTMATTER_RE = re.compile(r"\A---\s*\n.*?\n---\s*\n", re.DOTALL)
_FRONTMATTER_NAME_RE = re.compile(r"^(?:name|title):\s*(.+)$", re.MULTILINE)
_H1_RE = re.compile(r"^#\s+(.+)$", re.MULTILINE)


def _split_note(content, fallback_title):
    """Returns (title, body) with YAML frontmatter stripped from the body.

    Antigravity names 50+ files 'implementation_plan.md' and Claude memory files
    open with a frontmatter block, so the filename alone is a useless title and
    the frontmatter would eat the snippet. Prefer the first H1, then the
    frontmatter name/title.
    """
    body = content
    fm_title = ""
    fm = _FRONTMATTER_RE.match(content)
    if fm:
        body = content[fm.end():]
        name_match = _FRONTMATTER_NAME_RE.search(fm.group(0))
        if name_match:
            fm_title = name_match.group(1).strip().strip("'\"")
    h1 = _H1_RE.search(body)
    title = (h1.group(1).strip() if h1 else "") or fm_title or fallback_title
    return title[:120], body


def save_markdown_note(title, content, notes_dir=None):
    """Saves or appends a Markdown note inside companion/data/notes/."""
    target_dir = Path(notes_dir) if notes_dir is not None else DEFAULT_NOTES_DIR
    target_dir.mkdir(parents=True, exist_ok=True)

    clean_title = str(title or "Untitled Note").strip()
    slug = re.sub(r"[^a-zA-Z0-9_-]+", "_", clean_title.lower()).strip("_") or "note"
    file_path = target_dir / f"{slug}.md"

    body = str(content or "").strip()
    if file_path.exists():
        existing = file_path.read_text(encoding="utf-8", errors="ignore").rstrip()
        new_text = f"{existing}\n\n---\n\n{body}\n"
    else:
        new_text = f"# {clean_title}\n\n{body}\n"

    file_path.write_text(new_text, encoding="utf-8")
    with _CACHE_LOCK:
        _MARKDOWN_GENERATION["value"] += 1
        _MARKDOWN_LISTING_CACHE.clear()
    return {"ok": True, "path": str(file_path), "title": clean_title}


# Past this size a note's body hits are damped by sqrt(LONG_NOTE_CHARS / len).
# Presence-only scoring let one 200KB curriculum doc match nearly every question
# because it contains every common word; title hits are never damped.
LONG_NOTE_CHARS = 20000


def _length_factor(body_len):
    if body_len <= LONG_NOTE_CHARS:
        return 1.0
    return (LONG_NOTE_CHARS / float(body_len)) ** 0.5


def _score_note(content_lower, name_lower, raw_q, keywords):
    """Keyword score for one note plus the offset of its first hit (-1 if none)."""
    name_score = 0
    body_score = 0
    if raw_q and len(raw_q) >= 4 and raw_q in content_lower:
        body_score += 5
    if raw_q and len(raw_q) >= 3 and raw_q in name_lower:
        name_score += 4

    best_pos = -1
    for kw in keywords:
        if _keyword_in_text(kw, name_lower):
            name_score += 3
        if len(kw) <= 3:
            m = re.search(r"\b" + re.escape(kw) + r"\b", content_lower)
            pos = m.start() if m else -1
        else:
            pos = content_lower.find(kw)
        if pos != -1:
            body_score += 2
            if best_pos == -1:
                best_pos = pos
    if best_pos == -1 and raw_q:
        best_pos = content_lower.find(raw_q)
    score = name_score + body_score * _length_factor(len(content_lower))
    return round(score, 1), best_pos


def search_markdown_notes(query, extra_dirs=None, limit=6):
    """Searches every note source and returns relevant excerpt snippets, newest first on ties."""
    raw_q = str(query or "").strip().lower()
    keywords = extract_keywords(query)
    if not keywords:
        return []

    files = list_markdown_notes(extra_dirs=extra_dirs, max_files=MARKDOWN_SEARCH_MAX_FILES)
    matches = []

    for f_info in files:
        try:
            content = _read_note_cached(Path(f_info["path"]))
        except OSError:
            continue
        if not content.strip():
            continue

        title, body = _split_note(content, f_info["title"])
        name_lower = f"{f_info['name']} {title}".lower()
        score, best_pos = _score_note(body.lower(), name_lower, raw_q, keywords)
        if score <= 0:
            continue

        start = max(0, best_pos - 120) if best_pos > 0 else 0
        snippet = body[start:start + 500].strip()
        bonus = (2 if f_info.get("is_dedicated") else 0) + note_sources.recency_bonus(f_info["updated_at"])
        matches.append({
            "source": "markdown",
            "label": f_info.get("label") or "",
            "title": title,
            "file_name": f_info["name"],
            "folder": f_info["folder"],
            "path": f_info["path"],
            "updated_at": f_info["updated_at"],
            "snippet": snippet,
            "score": score + bonus,
        })

    matches.sort(key=lambda m: (m["score"], m["updated_at"]), reverse=True)
    return matches[:limit]


# =============================================================================
# 3. NOTION NOTES (Notion MCP / REST API Bridge)
# =============================================================================

def get_notion_token(config_path=None):
    """Resolves the user's Notion integration token if configured.

    Precedence: NOTION_API_KEY / NOTION_TOKEN env var ->
    config.json ``notion_token`` / ``notion_api_key``.
    """
    for env_key in ("NOTION_API_KEY", "NOTION_TOKEN"):
        val = os.environ.get(env_key, "").strip()
        if val:
            return val

    cfg = user_config.load_raw_config(config_path)
    for cfg_key in ("notion_token", "notion_api_key"):
        val = str(cfg.get(cfg_key) or "").strip()
        if val:
            return val
    return ""


def is_notion_configured(config_path=None):
    """True when a Notion token is available in env or config.json."""
    return bool(get_notion_token(config_path=config_path))


def _extract_notion_rich_text(rich_text_list):
    """Concatenates plain_text from a Notion rich_text array."""
    if not isinstance(rich_text_list, list):
        return ""
    return "".join(str(item.get("plain_text") or "") for item in rich_text_list if isinstance(item, dict)).strip()


def _extract_notion_page_title(page_obj):
    """Extracts the title property from a Notion page object."""
    props = page_obj.get("properties") or {}
    for prop in props.values():
        if isinstance(prop, dict) and prop.get("type") == "title":
            title = _extract_notion_rich_text(prop.get("title") or [])
            if title:
                return title
    return "Untitled Notion Page"


def _fetch_notion_page_text(page_id, headers, timeout=NOTION_TIMEOUT_SECONDS):
    """Fetches top block children from a Notion page and extracts readable text."""
    url = f"https://api.notion.com/v1/blocks/{page_id}/children?page_size=25"
    req = urllib.request.Request(url, headers=headers, method="GET")
    lines = []
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            for block in data.get("results") or []:
                if not isinstance(block, dict):
                    continue
                btype = block.get("type") or ""
                bdata = block.get(btype)
                if isinstance(bdata, dict) and "rich_text" in bdata:
                    txt = _extract_notion_rich_text(bdata.get("rich_text") or [])
                    if txt:
                        lines.append(txt)
    except Exception:
        pass
    return "\n".join(lines)


def search_notion_notes(query, limit=3, token=None, config_path=None, timeout=NOTION_TIMEOUT_SECONDS):
    """Queries Notion's /v1/search endpoint and returns matching page excerpts.

    Results (including empty ones from a failed call) are cached for
    NOTION_CACHE_TTL_SECONDS, so a Notion outage costs one timeout per minute
    rather than one per chat message. Page bodies are fetched in parallel, which
    caps a miss at about two timeouts instead of one per page plus the search.
    """
    api_token = token if token is not None else get_notion_token(config_path=config_path)
    if not api_token:
        return []

    keywords = extract_keywords(query)
    search_term = " ".join(keywords[:4]) if keywords else str(query or "").strip()
    cache_key = (api_token, search_term.lower(), limit)
    now = time.monotonic()
    with _CACHE_LOCK:
        cached = _NOTION_CACHE.get(cache_key)
    if cached is not None and cached[0] > now:
        return [dict(item) for item in cached[1]]

    results = _search_notion_uncached(api_token, search_term, limit, timeout)
    with _CACHE_LOCK:
        if len(_NOTION_CACHE) >= NOTION_CACHE_MAX_ENTRIES:
            _NOTION_CACHE.clear()
        _NOTION_CACHE[cache_key] = (time.monotonic() + NOTION_CACHE_TTL_SECONDS, results)
    return [dict(item) for item in results]


def _search_notion_uncached(api_token, search_term, limit, timeout):
    """Runs one Notion search plus parallel block fetches for the matched pages."""

    headers = {
        "Authorization": f"Bearer {api_token}",
        "Notion-Version": "2022-06-28",
        "Content-Type": "application/json",
    }

    payload = {
        "page_size": max(1, min(limit, 5)),
        "filter": {"value": "page", "property": "object"},
    }
    if search_term:
        payload["query"] = search_term

    req = urllib.request.Request(
        "https://api.notion.com/v1/search",
        data=json.dumps(payload).encode("utf-8"),
        headers=headers,
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            data = json.loads(resp.read().decode("utf-8"))
    except Exception:
        return []

    pages = [p for p in (data.get("results") or [])[:limit] if isinstance(p, dict)]
    if not pages:
        return []

    def _body(page):
        pid = page.get("id")
        return _fetch_notion_page_text(pid, headers=headers, timeout=timeout) if pid else ""

    # _fetch_notion_page_text swallows its own errors, so map() cannot raise here.
    with ThreadPoolExecutor(max_workers=len(pages)) as pool:
        bodies = list(pool.map(_body, pages))

    return [
        {
            "source": "notion",
            "page_id": page.get("id"),
            "title": _extract_notion_page_title(page),
            "text": body[:600] if body else "(Notion page matched by title)",
            "url": page.get("url") or "",
            "updated_at": page.get("last_edited_time"),
        }
        for page, body in zip(pages, bodies)
    ]


# =============================================================================
# 4. RAFIQ SQLITE DEVELOPER BRAIN (developer_profile.db)
# =============================================================================

def search_sqlite_brain(query, limit=10, db_path=memory.DB_PATH):
    """Searches Rafiq's SQLite memory across developer_notes, architecture_ideas,
    code_snippets, work_journals, and user_facts."""
    raw_q = str(query or "").strip().lower()
    keywords = extract_keywords(query)

    items = []

    # 1. Dedicated Developer Notes
    for note in memory.get_developer_notes(limit=100, db_path=db_path):
        hay = f"{note.get('title', '')} {note.get('content', '')} {note.get('tags', '')}".lower()
        score = _score_text(hay, raw_q, keywords, default_recent_score=1)
        if score > 0:
            items.append({
                "source": "rafiq_note",
                "title": note.get("title") or "Note",
                "text": note.get("content") or "",
                "tags": note.get("tags") or "",
                "updated_at": note.get("updated_at") or note.get("created_at"),
                "score": score + 1 + note_sources.recency_bonus(note.get("updated_at") or note.get("created_at")),
            })

    # 2. Architecture Ideas
    for idea in memory.get_architecture_ideas(db_path=db_path):
        hay = f"{idea.get('title', '')} {idea.get('concept', '')} {idea.get('implementation_plan', '')}".lower()
        score = _score_text(hay, raw_q, keywords)
        if score > 0:
            plan = f" | Plan: {idea['implementation_plan']}" if idea.get("implementation_plan") else ""
            items.append({
                "source": "architecture_idea",
                "title": idea.get("title") or "Architecture Idea",
                "text": f"{idea.get('concept', '')}{plan}",
                "status": idea.get("status") or "idea",
                "updated_at": idea.get("updated_at"),
                "score": score + note_sources.recency_bonus(idea.get("updated_at")),
            })

    # 3. Code Snippets
    for snip in memory.get_code_snippets(db_path=db_path):
        hay = f"{snip.get('title', '')} {snip.get('language', '')} {snip.get('explanation', '')} {snip.get('tags', '')} {snip.get('code', '')}".lower()
        score = _score_text(hay, raw_q, keywords)
        if score > 0:
            items.append({
                "source": "code_snippet",
                "title": f"{snip.get('title')} ({snip.get('language')})",
                "text": f"{snip.get('explanation') or ''}\n{snip.get('code', '')[:300]}".strip(),
                "updated_at": snip.get("created_at"),
                "score": score + note_sources.recency_bonus(snip.get("created_at")),
            })

    # 4. Sprint Work Journals
    for journal in memory.get_work_journals(limit=25, db_path=db_path):
        hay = f"{journal.get('title', '')} {journal.get('notes', '')}".lower()
        score = _score_text(hay, raw_q, keywords)
        if score > 0:
            items.append({
                "source": "work_journal",
                "title": journal.get("title") or "Sprint Reflection",
                "text": journal.get("notes") or "",
                "updated_at": journal.get("timestamp"),
                "score": score + note_sources.recency_bonus(journal.get("timestamp")),
            })

    # 5. User Facts
    for fact in memory.get_user_facts(db_path=db_path):
        hay = f"{fact.get('category', '')} {fact.get('fact', '')}".lower()
        score = _score_text(hay, raw_q, keywords)
        if score > 0:
            items.append({
                "source": "user_fact",
                "title": f"Fact ({fact.get('category', 'general')})",
                "text": fact.get("fact") or "",
                "score": score,
            })

    items.sort(key=lambda x: x["score"], reverse=True)
    return items[:limit]


def _score_text(haystack_lower, raw_q, keywords, default_recent_score=0):
    if not keywords:
        return default_recent_score if not raw_q else 0
    score = 0
    if raw_q and len(raw_q) >= 4 and raw_q in haystack_lower:
        score += 5
    for kw in keywords:
        if _keyword_in_text(kw, haystack_lower):
            score += 2
    return score


# =============================================================================
# 5. UNIFIED SEARCH & PROMPT CONTEXT BUILDER FOR RAFIQ'S BRAIN
# =============================================================================

def search_all_knowledge(
    query,
    limit=10,
    db_path=memory.DB_PATH,
    excalidraw_path=None,
    notes_dirs=None,
    notion_token=None,
):
    """Searches across Excalidraw, Rafiq SQLite Brain, local Markdown files, and Notion."""
    return {
        "excalidraw": search_excalidraw_notes(query, limit=limit, storage_path=excalidraw_path),
        "sqlite": search_sqlite_brain(query, limit=limit, db_path=db_path),
        "markdown": search_markdown_notes(query, extra_dirs=notes_dirs, limit=min(limit, 6)),
        "notion": search_notion_notes(query, limit=min(limit, 3), token=notion_token),
    }


def _detect_requested_excalidraw_page(user_message, excalidraw_index):
    """Checks if the user's message names a specific Excalidraw page or asks for the active page."""
    if not user_message or not excalidraw_index.get("available"):
        return None

    msg_lower = str(user_message).lower()
    pages = excalidraw_index.get("pages") or []

    # Check if any page name is explicitly mentioned in the message
    best_page = None
    best_len = 0
    for pg in pages:
        pname = pg["name"].strip().lower()
        if len(pname) >= 2 and _keyword_in_text(pname, msg_lower) and len(pname) > best_len:
            best_page = pg
            best_len = len(pname)

    if best_page is not None:
        return best_page

    # If user explicitly mentions excalidraw / canvas / active page / current page / my notes
    if any(term in msg_lower for term in ("excalidraw", "canvas", "active page", "current page", "scratchpad")):
        if "scratchpad" in msg_lower:
            for pg in pages:
                if pg.get("is_scratchpad") or "scratchpad" in pg["name"].lower():
                    return pg
        for pg in pages:
            if pg.get("is_active"):
                return pg
        if pages:
            return pages[0]

    return None


def _dated(value):
    """' (YYYY-MM-DD)' suffix for a context line, or '' when the date is unknown."""
    day = note_sources.format_day(value)
    return f" ({day})" if day else ""


def _markdown_origin(hit):
    """'Obsidian: Raft notes' for discovered sources, 'folder/file.md' for plain dirs."""
    if hit.get("label"):
        return f"{hit['label']}: {hit.get('title') or hit['file_name']}"
    return f"{hit['folder']}/{hit['file_name']}"


# Notion returns its own relevance order but no score. These place its top hits
# alongside a solid two-keyword local match instead of always first or last.
NOTION_TOP_SCORE = 7
_SNIPPET_CHARS = 270


def _hit_line(origin, updated_at, text):
    clean_txt = str(text or "").replace("\n", " | ")[:_SNIPPET_CHARS]
    return f"  • [{origin}]{_dated(updated_at)} {clean_txt}"


def _rank_hits(results, skip_excalidraw_page_id=None):
    """Merges every source's hits into one list of context lines, best score first.

    Sources used to get their own sections in a fixed order, so Excalidraw hits
    used up the whole character budget and the more relevant Obsidian/Antigravity
    notes never reached Rafiq. One merged ranking spends the budget on the best
    hits wherever they live.
    """
    scored = []
    for h in results.get("excalidraw") or []:
        if h["page_id"] == skip_excalidraw_page_id:
            continue  # that page was already dumped in full above
        folder_prefix = f"{h['folder_name']}/" if h.get("folder_name") else ""
        origin = f"Excalidraw: {folder_prefix}{h['page_name']}"
        scored.append((h["score"], _hit_line(origin, h.get("updated_at"), h["text"])))
    for h in results.get("sqlite") or []:
        origin = f"Rafiq {h['source'].replace('_', ' ')}: {h['title']}"
        scored.append((h["score"], _hit_line(origin, h.get("updated_at"), h["text"])))
    for h in results.get("markdown") or []:
        scored.append((h["score"], _hit_line(_markdown_origin(h), h.get("updated_at"), h["snippet"])))
    for rank, h in enumerate(results.get("notion") or []):
        origin = f"Notion: {h['title']}"
        scored.append((NOTION_TOP_SCORE - rank, _hit_line(origin, h.get("updated_at"), h["text"])))

    # Stable sort keeps each source's internal order among equal scores
    scored.sort(key=lambda pair: pair[0], reverse=True)
    return [line for _, line in scored]


def build_knowledge_context(
    user_message="",
    db_path=memory.DB_PATH,
    excalidraw_path=None,
    notes_dirs=None,
    notion_token=None,
    max_chars=2400,
):
    """Builds the knowledge & notes context block injected into Rafiq's system prompt.

    Combines:
    1. Overview of connected Excalidraw pages, SQLite notes, and Markdown files
    2. Direct page notes if the user mentions a specific Excalidraw page (e.g. 'SWE', 'Trading')
    3. Keyword-matched notes across Excalidraw, SQLite Brain, Markdown files, and Notion
    4. Recent saved developer notes and learned facts
    """
    lines = [
        "\nCONNECTED NOTES & KNOWLEDGE BASE (EXCALIDRAW, OBSIDIAN, CLAUDE MEMORY, ANTIGRAVITY, MARKDOWN, NOTION, SQLITE BRAIN):",
        "(Dates in parentheses are when a note was last edited; when notes disagree, trust the newer one.)",
    ]
    header_len = len(lines)
    used_chars = 0

    def _append(line):
        nonlocal used_chars
        if used_chars + len(line) > max_chars:
            return False
        lines.append(line)
        used_chars += len(line) + 1
        return True

    # 1. Excalidraw Notebooks summary
    ex_idx = _get_excalidraw_index(storage_path=excalidraw_path)
    if ex_idx.get("available"):
        pages = ex_idx.get("pages") or []
        page_summaries = []
        for pg in pages:
            folder_tag = f" [{pg['folder_name']}]" if pg.get("folder_name") else ""
            active_tag = " (ACTIVE)" if pg.get("is_active") else ""
            page_summaries.append(f"'{pg['name']}'{folder_tag}{active_tag} ({pg['note_count']} notes)")
        if page_summaries:
            _append(f"- Excalidraw Notebooks Connected ({len(pages)} pages): {', '.join(page_summaries)}")

    # 2. Always include recent developer_notes from SQLite so newly added notes are immediately known
    recent_dev_notes = memory.get_developer_notes(limit=6, db_path=db_path)
    if recent_dev_notes:
        _append("- Saved Rafiq Study/Dev Notes:")
        for dn in recent_dev_notes:
            tag_str = f" [{dn['tags']}]" if dn.get("tags") else ""
            snippet = str(dn.get("content") or "").replace("\n", " ")[:220]
            _append(f"  * {dn['title']}{tag_str}{_dated(dn.get('updated_at') or dn.get('created_at'))}: {snippet}")

    # 3. Include high-signal custom user facts (excluding verbose auto-scan facts)
    facts = memory.get_user_facts(db_path=db_path)
    custom_facts = [
        f for f in facts
        if f.get("source") not in ("system", "git", "history.csv", "workspace")
        and not str(f.get("source") or "").startswith("scan:")
    ]
    if custom_facts:
        _append("- Learned Patient Facts & Preferences:")
        for cf in custom_facts[:6]:
            _append(f"  * [{cf.get('category', 'note')}] {cf.get('fact', '')[:180]}")

    # 4. If user_message is present, retrieve targeted notes to clear their doubts
    msg = str(user_message or "").strip()
    if msg:
        target_page = _detect_requested_excalidraw_page(msg, ex_idx)
        if target_page is not None:
            p_notes = target_page.get("notes") or []
            _append(
                f"\n[EXCALIDRAW PAGE '{target_page['name']}' "
                f"({len(p_notes)} notes on canvas)]:"
            )
            # Filter by keywords within that page if there are many notes, else show top notes
            kws = extract_keywords(msg)
            page_name_tokens = set(extract_keywords(target_page["name"]))
            topic_kws = [k for k in kws if k not in page_name_tokens]

            if topic_kws and len(p_notes) > 12:
                scored = []
                for n in p_notes:
                    t_low = n["text"].lower()
                    s = sum(2 for k in topic_kws if k in t_low)
                    scored.append((s, n))
                scored.sort(key=lambda pair: pair[0], reverse=True)
                selected_notes = [n for s, n in scored[:15] if s > 0] or [n for _, n in scored[:12]]
            else:
                selected_notes = p_notes[:18]

            for n in selected_notes:
                clean_txt = n["text"].replace("\n", " | ")[:260]
                if not _append(f"  • {clean_txt}"):
                    break

        # Only run cross-source keyword search when the message has real search terms;
        # greetings/short replies ('hi', 'ok', 'thanks') skip disk scanning and prompt bloat.
        msg_keywords = extract_keywords(msg)
        results = (
            search_all_knowledge(
                msg,
                limit=6,
                db_path=db_path,
                excalidraw_path=excalidraw_path,
                notes_dirs=notes_dirs,
                notion_token=notion_token,
            )
            if msg_keywords
            else {}
        )

        target_pid = target_page["id"] if target_page else None
        ranked = _rank_hits(results, skip_excalidraw_page_id=target_pid)
        if ranked:
            _append("\n[MATCHING NOTES, BEST FIRST]:")
            for line in ranked:
                if not _append(line):
                    break

    # Header-only means nothing was found; returning it would put an empty
    # knowledge block into every system prompt, greetings included.
    return "\n".join(lines) if len(lines) > header_len else ""
