"""FastAPI backend for Rafiq Mission Control.

Runs inside the always-on widget daemon (app.py) on a background thread, so it
shares the same live health_manager instance as the tray, avatar and Telegram
bot. The API can approve tool calls - i.e. run arbitrary commands on this
machine - so binding to 127.0.0.1 is not enough on its own: any web page the
user visits can still send requests to localhost, and DNS rebinding lets a
hostile page read the responses. LocalOnlyGuard therefore enforces, on every
request:
  - a Host allow-list (127.0.0.1:<port>, localhost:<port>), which is what
    defeats DNS rebinding (the browser sends the attacker's hostname);
  - a per-launch random token on every route except /, /world, /api/ping and
    the World's static assets, sent as the X-Rafiq-Token header (or ?token=
    for /api/events only, because EventSource cannot set headers). It reaches
    the real UI by being injected into the two pages, which only a
    correct-Host request can load. The assets are exempt because
    <script type="module"> and import cannot send headers either; they are
    the same public source files for everyone and never contain the token;
  - for state-changing methods, a present Origin header must be ours.

Endpoints:
    GET  /                              Mission Control UI
    GET  /world                         Rafiq World page
    GET  /world/{name}                  the World's own .js / .css / .json / .glb files
    GET  /api/world                     the World model: projects, workers, totals
    POST /api/world/open                {"project": id, "where": "folder" | "terminal"}
    POST /api/world/seen                {"stages": {id: 1-9}}, the stages the user was shown
    GET  /api/ping                      liveness probe (used by the app window)
    GET  /api/snapshot                  sessions + health in one payload
    GET  /api/events                    Server-Sent Events stream of snapshots (1s)
    GET  /api/health                    vitals, sleep history, fatigue history
    POST /api/health/water              log one glass of water
    POST /api/health/fatigue            {"score": 1-10}
    GET  /api/sessions                  live Antigravity / Claude Code sessions
    POST /api/sessions/{id}/permission  {"decision": "allow" | "deny", "prompt_id": str}
    POST /api/sessions/{id}/focus       bring the session's terminal forward (no typing)
    GET  /api/memory                    developer DNA, profile, learned facts
    POST /api/memory/facts              {"category": str, "fact": str}
    DELETE /api/memory/facts/{id}
    GET  /api/history                   daily prompt/duration totals from history.csv
"""

import asyncio
import base64
import csv
import hashlib
import hmac
from collections import OrderedDict
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import secrets
import socket
import sys
import threading
import time
from typing import Annotated, Literal
from urllib.parse import parse_qs

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, Response, StreamingResponse
from pydantic import BaseModel, Field

import permission_delivery
import status_store
import widget_control
from companion import personal_os, personal_os_llm, project_opener, world_sources
from companion.brain import knowledge, memory
from companion.dashboard import DEFAULT_PORT
from companion.dashboard.icon import HEAD_FACE_PATH
from companion.health.sensor import health_manager
from companion.system_monitor import get_system_monitor

STATIC_DIR = Path(__file__).resolve().parent / "static"
# Read once at import, not per request. A running server's routes are frozen at
# startup, so re-reading index.html from disk let a daemon started before a code
# change serve the *newer* UI: the To-Do tab rendered fine, then every
# POST /api/todos 404'd because that process had no such route. Pairing the
# cached HTML with the routes that were registered alongside it removes the
# whole failure mode - a stale daemon now simply serves its own older page.
INDEX_HTML = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
WORLD_DIR = STATIC_DIR / "world"
WORLD_PAGE_NAME = "index.html"
# Hardcoded because mimetypes reads the Windows registry, where another program
# can have remapped .js to text/plain; with nosniff the browser would then
# refuse to run every module.
WORLD_CONTENT_TYPES = {
    ".js": "text/javascript; charset=utf-8",
    ".css": "text/css; charset=utf-8",
    ".json": "application/json; charset=utf-8",
    ".glb": "model/gltf-binary",
}


def load_world_files(folder):
    """Reads the World page and its assets into {name: bytes}.

    Read up front for the same reason as INDEX_HTML. It also means a request
    only ever picks a key of this dict and never becomes a file path, so there
    is nothing for a path traversal to reach. A missing folder or unreadable
    file costs the World, not Mission Control and its approve buttons.
    """
    files = {}
    try:
        entries = sorted(folder.iterdir())
    except OSError:
        return files
    for entry in entries:
        if entry.name != WORLD_PAGE_NAME and entry.suffix not in WORLD_CONTENT_TYPES:
            continue
        try:
            files[entry.name] = entry.read_bytes()
        except OSError:
            continue
    return files


def _without_crlf(data):
    # The same commit has CRLF or LF files depending on how it was checked out
    # or copied. Hashed as they are, identical code looked out of date.
    return data.replace(b"\r\n", b"\n")


def compute_source_hash(index_html, world_files):
    digest = hashlib.sha1(_without_crlf(Path(__file__).read_bytes() + index_html.encode("utf-8")))
    for name, data in sorted(world_files.items()):
        data = _without_crlf(data)
        # The length keeps names and contents from running into each other, so
        # moving bytes from one file to the next still changes the hash.
        digest.update(f"\0{name}\0{len(data)}\0".encode("utf-8"))
        digest.update(data)
    return digest.hexdigest()[:12]


WORLD_FILES = load_world_files(WORLD_DIR)
# Identifies the exact code this process is running; /api/ping reports it and
# app_window.py compares it against its own. A Mission Control window opened
# after an edit therefore notices it is being served by a daemon that predates
# it, instead of driving a UI full of endpoints that do not exist yet.
SOURCE_HASH = compute_source_hash(INDEX_HTML, WORLD_FILES)
SSE_INTERVAL_SECONDS = 1.0

TOKEN_HEADER = "x-rafiq-token"
TOKEN_QUERY_PARAM = "token"
TOKEN_PLACEHOLDER = "__RAFIQ_TOKEN__"
FACE_PLACEHOLDER = "__RAFIQ_FACE__"
# Used only when the PNG has not been written yet (a fresh checkout opened
# before the widget's first launch). Kept identical to the old header art so a
# missing file degrades to the previous look instead of a broken image.
FACE_FALLBACK = '<div class="face"><i></i></div>'
# Deny by default: everything needs the token except these exact paths (and the
# exact World asset paths, see LocalOnlyGuard). The two pages have to be
# reachable to hand the token out; ping lets app_window.py (a separate process
# with no token) probe liveness and returns nothing private.
TOKEN_EXEMPT_PATHS = frozenset({"/", "/world", "/api/ping"})
QUERY_TOKEN_PATHS = frozenset({"/api/events"})
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
WORLD_METHODS = ("GET", "HEAD")
INDEX_SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    # The page carries the token and approve buttons: no framing (clickjacking)
    # and no Referer leaking it anywhere.
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
}
WORLD_PAGE_HEADERS = {
    **INDEX_SECURITY_HEADERS,
    "X-Content-Type-Options": "nosniff",
    # The World draws project and session names it did not write. If one ever
    # reaches the markup unescaped, this keeps it from running a script or
    # sending the token elsewhere. Only style *attributes* may be inline: the
    # page positions its labels with them.
    "Content-Security-Policy": "; ".join((
        "default-src 'none'",
        "script-src 'self'",
        "style-src 'self'",
        "style-src-attr 'unsafe-inline'",
        "img-src 'self' blob: data:",
        "connect-src 'self'",
        "base-uri 'none'",
        "form-action 'none'",
        "frame-ancestors 'none'",
    )),
}
WORLD_ASSET_HEADERS = {
    "Cache-Control": "no-store",
    "X-Content-Type-Options": "nosniff",
    "Referrer-Policy": "no-referrer",
}


# World project ids are built from paths, which can be long.
WORLD_ID_MAX_CHARS = 4096
WORLD_SEEN_MAX_ENTRIES = 2000


class PowerIn(BaseModel):
    on: bool


class FatigueIn(BaseModel):
    score: int = Field(ge=1, le=10)


class PermissionIn(BaseModel):
    decision: str
    # Fingerprint of the exact prompt the page showed (session_to_dict's
    # prompt_id). Without it a stale page would approve whatever prompt is
    # pending in that session NOW, not the one the user read.
    prompt_id: str = Field(default="", max_length=64)


class FactIn(BaseModel):
    category: str = Field(min_length=1, max_length=40)
    fact: str = Field(min_length=1, max_length=500)


class TodoIn(BaseModel):
    title: str = Field(min_length=1, max_length=300)
    project: str = Field(default="", max_length=120)
    recurrence: str = Field(default="", max_length=20)


class NoteIn(BaseModel):
    title: str = Field(min_length=1, max_length=120)
    content: str = Field(min_length=1, max_length=8000)
    tags: str = Field(default="", max_length=200)
    target: str = Field(default="brain", max_length=40)
    excalidraw_page: str = Field(default="General Notes", max_length=120)


class PosProjectIn(BaseModel):
    name: str = Field(min_length=1, max_length=120)
    slug: str = Field(default="", max_length=120)
    state: str = Field(default="incubation", max_length=20)
    lane: str = Field(default="", max_length=20)
    project_type: str = Field(default="default", max_length=20)
    objective: str = Field(default="", max_length=500)
    current_milestone: str = Field(default="", max_length=300)
    repo_path: str = Field(default="", max_length=400)
    parked_until: str = Field(default="", max_length=10)
    park_reason: str = Field(default="", max_length=300)
    swap_out_slug: str = Field(default="", max_length=120)


class PosProjectStateIn(BaseModel):
    state: str = Field(min_length=1, max_length=20)
    parked_until: str = Field(default="", max_length=10)
    park_reason: str = Field(default="", max_length=300)
    swap_out_slug: str = Field(default="", max_length=120)


class PosIdeaIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    problem: str = Field(default="", max_length=500)
    estimated_value: int = Field(default=3, ge=1, le=5)
    suggested_project: str = Field(default="", max_length=120)
    parked_until: str = Field(default="", max_length=10)
    park_reason: str = Field(default="", max_length=300)
    use_ai: bool = Field(default=False)


class PosIdeaReviewIn(BaseModel):
    status: str = Field(min_length=1, max_length=20)
    parked_until: str = Field(default="", max_length=10)
    park_reason: str = Field(default="", max_length=300)


class PosHandoffIn(BaseModel):
    project_slug: str = Field(min_length=1, max_length=120)
    what_i_was_doing: str = Field(default="", max_length=1000)
    what_changed: str = Field(default="", max_length=1000)
    current_state: str = Field(default="", max_length=500)
    blocker: str = Field(default="", max_length=500)
    next_action: str = Field(default="", max_length=500)
    relevant_files: str = Field(default="", max_length=500)
    resume_cost: str = Field(default="low", max_length=10)
    use_ai: bool = Field(default=False)


class PosOutputIn(BaseModel):
    project_slug: str = Field(min_length=1, max_length=120)
    activity: str = Field(default="", max_length=300)
    output: str = Field(default="", max_length=300)
    outcome: str = Field(default="", max_length=300)
    impact: str = Field(default="", max_length=300)


class WorldOpenIn(BaseModel):
    project: str = Field(min_length=1, max_length=WORLD_ID_MAX_CHARS)
    where: Literal["folder", "terminal"]


class WorldSeenIn(BaseModel):
    # Strict, because pydantic otherwise reads true and "1" as stage 1.
    stages: dict[
        Annotated[str, Field(max_length=WORLD_ID_MAX_CHARS)],
        Annotated[int, Field(strict=True, ge=1, le=9)],
    ] = Field(max_length=WORLD_SEEN_MAX_ENTRIES)


class PosHandoffDraftIn(BaseModel):
    project_slug: str = Field(min_length=1, max_length=120)
    notes: str = Field(default="", max_length=2000)


class PosReviewIn(BaseModel):
    week_start: str = Field(default="", max_length=10)
    summary_md: str = Field(default="", max_length=4000)
    decisions_md: str = Field(default="", max_length=2000)


# --- Serializers -------------------------------------------------------------

def session_to_dict(s):
    return {
        "id": s.session_id,
        "project": s.project,
        "tool": s.tool or "claude",
        "tool_label": status_store.tool_display_name(s.tool),
        "status": s.display_status,
        "task": s.task or s.prompt or "",
        "current_tool": s.current_tool,
        "current_tool_detail": s.current_tool_detail,
        "alert": s.alert_full or s.alert,
        "alert_cut": permission_delivery.is_request_text_cut(s),
        "cut_notice": permission_delivery.cut_notice(s) if permission_delivery.is_request_text_cut(s) else "",
        "asks_in_terminal": permission_delivery.asks_in_terminal(s),
        "prompt_id": permission_delivery.prompt_fingerprint(s) if s.status == "permission" else "",
        # False for a Claude Code prompt no hook is waiting on: the page shows
        # "answer in the terminal" + focus instead of approve/deny.
        "can_approve": permission_delivery.is_remotely_answerable(s),
        "model": status_store.short_model_label(s.model) if s.model else "",
        "context_tokens": s.context_tokens,
        "context_label": status_store.format_tokens(s.context_tokens) if s.context_tokens else "",
        "started_at": s.started_at,
        "updated_at": s.updated_at,
        "turn_started_at": s.turn_started_at,
        "turn_duration": s.turn_duration,
    }


def get_sessions_payload():
    return [session_to_dict(s) for s in status_store.get_sessions()]


def get_health_payload():
    summary = health_manager.get_health_summary()
    return {
        "vitals": summary,
        "sleep_history": memory.get_sleep_history(days=14),
        "fatigue_history": memory.get_fatigue_history(limit=20),
    }


def get_snapshot():
    try:
        import openrouter_credits
        openrouter_data = openrouter_credits.get_credits()
    except Exception:
        openrouter_data = {}
    try:
        system_data = get_system_monitor().get_snapshot()
    except Exception:
        system_data = {}
    return {
        "time": datetime.now().isoformat(timespec="seconds"),
        "sessions": get_sessions_payload(),
        "vitals": health_manager.get_health_summary(),
        "openrouter": openrouter_data,
        "system": system_data,
    }


_history_cache_lock = threading.Lock()
_history_cache = {}  # (str(path), days) -> (sig, result)


def read_history_daily(days=14, csv_path=None):
    """Aggregates history.csv into per-day prompt counts and agent time."""
    path = Path(csv_path) if csv_path else status_store.HISTORY_CSV_PATH
    today = datetime.now().date()
    today_iso = today.isoformat()

    stat_sig = None
    try:
        st = path.stat()
        stat_sig = (st.st_mtime_ns, st.st_size, today_iso)
    except OSError:
        stat_sig = None

    cache_key = (str(path), days)
    if stat_sig is not None:
        with _history_cache_lock:
            cached = _history_cache.get(cache_key)
            if cached is not None and cached[0] == stat_sig:
                return cached[1]

    buckets = OrderedDict()
    for i in range(days - 1, -1, -1):
        d = today - timedelta(days=i)
        buckets[d.isoformat()] = {"date": d.isoformat(), "prompts": 0, "minutes": 0.0, "tokens": 0}
    projects = {}

    if path.exists():
        try:
            with open(path, encoding="utf-8", errors="replace", newline="") as f:
                for row in csv.DictReader(f):
                    try:
                        ts = datetime.fromisoformat(row.get("timestamp", "")).astimezone()
                    except ValueError:
                        continue
                    key = ts.date().isoformat()
                    if key not in buckets:
                        continue
                    b = buckets[key]
                    b["prompts"] += 1
                    b["minutes"] += float(row.get("duration_seconds") or 0) / 60.0
                    b["tokens"] += int(float(row.get("tokens_in") or 0)) + int(float(row.get("tokens_out") or 0))
                    proj = row.get("project") or "unknown"
                    projects[proj] = projects.get(proj, 0) + 1
        except OSError:
            pass

    for b in buckets.values():
        b["minutes"] = round(b["minutes"], 1)
    top = sorted(projects.items(), key=lambda kv: kv[1], reverse=True)[:6]
    result = {"daily": list(buckets.values()), "top_projects": [{"project": p, "prompts": n} for p, n in top]}
    if stat_sig is not None:
        with _history_cache_lock:
            _history_cache[cache_key] = (stat_sig, result)
    return result


# --- Request guard -----------------------------------------------------------

def allowed_hosts(port):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    if port == 80:
        hosts |= {"127.0.0.1", "localhost"}
    return frozenset(hosts)


def allowed_origins(port):
    return frozenset(f"http://{h}" for h in allowed_hosts(port))


PORT_RETRY_SECONDS = 1


class LocalOnlyGuard:
    """Pure ASGI middleware (not BaseHTTPMiddleware, which buffers and breaks
    the SSE stream's disconnect handling). See the module docstring for why
    each check exists."""

    def __init__(self, app, port, token):
        self.app = app
        self.hosts = allowed_hosts(port)
        self.origins = allowed_origins(port)
        self.token = token.encode("utf-8")
        # Whole paths, never a "/world/" prefix: a prefix would also exempt
        # names that do not exist and any route added below it later.
        self.world_asset_paths = frozenset(
            f"/world/{name}" for name in WORLD_FILES if name != WORLD_PAGE_NAME
        )

    async def __call__(self, scope, receive, send):
        if scope["type"] == "lifespan":
            await self.app(scope, receive, send)
            return
        if scope["type"] != "http":
            # No websocket routes exist; refuse rather than pass unguarded.
            if scope["type"] == "websocket":
                await send({"type": "websocket.close", "code": 1008})
            return

        rejection = self.check(scope)
        if rejection is not None:
            status, detail = rejection
            await JSONResponse({"detail": detail}, status_code=status)(scope, receive, send)
            return
        await self.app(scope, receive, send)

    def check(self, scope):
        headers = {}
        for raw_name, raw_value in scope.get("headers") or []:
            headers.setdefault(raw_name.decode("latin-1").lower(), []).append(
                raw_value.decode("latin-1")
            )

        hosts = headers.get("host", [])
        if len(hosts) != 1 or hosts[0].strip().lower() not in self.hosts:
            return 403, "forbidden host"

        origins = headers.get("origin", [])
        if scope.get("method", "GET").upper() not in SAFE_METHODS and origins:
            if len(origins) != 1 or origins[0].strip().lower() not in self.origins:
                return 403, "forbidden origin"

        path = scope.get("path", "")
        if path in TOKEN_EXEMPT_PATHS:
            return None
        if path in self.world_asset_paths and scope.get("method") in WORLD_METHODS:
            return None
        supplied = headers.get(TOKEN_HEADER, [""])[0]
        if not supplied and path in QUERY_TOKEN_PATHS:
            query = parse_qs((scope.get("query_string") or b"").decode("latin-1"))
            supplied = (query.get(TOKEN_QUERY_PARAM) or [""])[0]
        if not supplied or not hmac.compare_digest(supplied.encode("utf-8"), self.token):
            return 401, "missing or invalid token"
        return None


def _face_markup():
    """Inlines the avatar's head as a data URI for the page header.

    Inlined rather than linked because an <img> cannot send the token header,
    and adding a token-in-query route would widen the one path the token is
    allowed to travel in a URL (currently /api/events only). The file is read
    per request - it is a few KB and the page is fetched once per window.
    """
    try:
        data = HEAD_FACE_PATH.read_bytes()
    except OSError:
        return FACE_FALLBACK
    encoded = base64.b64encode(data).decode("ascii")
    return f'<img class="face" src="data:image/png;base64,{encoded}" alt="">'


def render_index(token):
    return INDEX_HTML.replace(TOKEN_PLACEHOLDER, token).replace(
        FACE_PLACEHOLDER, _face_markup()
    )


def render_world_page(token):
    """None when there is no page to serve."""
    page = WORLD_FILES.get(WORLD_PAGE_NAME)
    if page is None:
        return None
    return page.decode("utf-8", errors="replace").replace(TOKEN_PLACEHOLDER, token)


# --- App ---------------------------------------------------------------------

def create_app(port=None, token=None):
    """`token` defaults to a fresh random value per launch; it is never
    persisted, so a leaked one dies with the process. Exposed on app.state
    for tests and in-process callers."""
    port = port or get_port()
    token = token or secrets.token_urlsafe(32)
    app = FastAPI(
        title="Rafiq Mission Control", docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.port = port
    app.state.token = token
    app.add_middleware(LocalOnlyGuard, port=port, token=token)

    @app.get("/")
    def index():
        return HTMLResponse(render_index(token), headers=INDEX_SECURITY_HEADERS)

    @app.api_route("/world", methods=list(WORLD_METHODS))
    def world_page():
        html = render_world_page(token)
        if html is None:
            raise HTTPException(404, "the World page is not installed")
        return HTMLResponse(html, headers=WORLD_PAGE_HEADERS)

    @app.api_route("/world/{name}", methods=list(WORLD_METHODS))
    def world_asset(name: str):
        # The page itself is only served by /world, which fills in the token.
        if name == WORLD_PAGE_NAME or name not in WORLD_FILES:
            raise HTTPException(404, "not found")
        return Response(
            WORLD_FILES[name],
            media_type=WORLD_CONTENT_TYPES[Path(name).suffix],
            headers=WORLD_ASSET_HEADERS,
        )

    @app.get("/api/world")
    def world():
        return world_sources.get_world()

    @app.post("/api/world/open")
    def open_world_project(body: WorldOpenIn):
        # The id only picks one of the World's own projects. What gets opened
        # is the folder the server found for it, never the client's text.
        root = world_sources.find_project_root(body.project)
        if root is None or not project_opener.is_openable(root):
            raise HTTPException(404, "project not found")
        if body.where == "folder":
            opened = project_opener.open_folder(root)
        else:
            opened = project_opener.open_terminal(root)
        if not opened:
            raise HTTPException(502, f"could not open the {body.where}")
        return {"ok": True}

    @app.post("/api/world/seen")
    def record_world_stages(body: WorldSeenIn):
        if not world_sources.record_seen_stages(body.stages):
            raise HTTPException(503, "could not save the seen stages")
        return {"ok": True}

    @app.get("/api/ping")
    def ping():
        return {"ok": True, "service": "rafiq-mission-control", "source": SOURCE_HASH}

    @app.get("/api/power")
    def power():
        return {"on": not widget_control.is_off()}

    @app.post("/api/power")
    def set_power(body: PowerIn):
        # Only a mark on disk. The widget and its keeper look for it and leave by
        # themselves, after this answer has been sent.
        if body.on:
            widget_control.turn_on()
        else:
            widget_control.turn_off()
        return {"on": body.on}

    @app.get("/api/snapshot")
    def snapshot():
        return get_snapshot()

    @app.get("/api/events")
    async def events(request: Request):
        async def stream():
            while True:
                if await request.is_disconnected():
                    break
                try:
                    data = await asyncio.to_thread(get_snapshot)
                    yield f"data: {json.dumps(data)}\n\n"
                except Exception as e:
                    yield f"event: error\ndata: {json.dumps(str(e))}\n\n"
                await asyncio.sleep(SSE_INTERVAL_SECONDS)

        return StreamingResponse(
            stream(),
            media_type="text/event-stream",
            headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
        )

    @app.get("/api/health")
    def health():
        return get_health_payload()

    @app.post("/api/health/water")
    def water():
        health_manager.ergonomics.log_water(1)
        return {"water_count": health_manager.ergonomics.water_count}

    @app.post("/api/health/fatigue")
    def fatigue(body: FatigueIn):
        memory.log_health_vitals(fatigue_score=body.score)
        return {"ok": True, "score": body.score}

    @app.get("/api/sessions")
    def sessions():
        return get_sessions_payload()

    @app.get("/api/openrouter")
    def openrouter():
        try:
            import openrouter_credits
            return openrouter_credits.get_credits()
        except Exception as e:
            return {"status": "error", "error": str(e)}

    @app.get("/api/system")
    def system_telemetry():
        return get_system_monitor().get_snapshot()

    @app.post("/api/system/speedtest")
    def trigger_wifi_speedtest():
        started = get_system_monitor().run_speed_test_async()
        return {"ok": True, "started": started}

    @app.get("/api/system/logs")
    def system_telemetry_logs(limit: int = 60, speed_limit: int = 25):
        return memory.get_telemetry_logs(
            limit=max(1, min(limit, 500)),
            speed_limit=max(1, min(speed_limit, 100)),
        )

    @app.post("/api/sessions/{session_id}/permission")
    async def permission(session_id: str, body: PermissionIn):
        decision = body.decision.lower()
        if decision not in ("allow", "deny"):
            raise HTTPException(400, "decision must be 'allow' or 'deny'")
        session = next((s for s in status_store.get_sessions() if s.session_id == session_id), None)
        if session is None:
            raise HTTPException(404, "session not found")
        if session.display_status != "permission":
            raise HTTPException(409, "session is not waiting for permission")
        current = permission_delivery.prompt_fingerprint(session)
        if not body.prompt_id or not hmac.compare_digest(body.prompt_id.encode("utf-8"), current.encode("utf-8")):
            raise HTTPException(409, "this prompt is no longer pending - refresh and review the new one")
        if not permission_delivery.is_remotely_answerable(session):
            raise HTTPException(409, "this prompt can only be answered in the terminal")
        if permission_delivery.approves(session, decision) and permission_delivery.is_request_text_cut(session):
            raise HTTPException(409, permission_delivery.cut_notice(session))
        # deliver() waits up to ~2s for the hook to pick the answer up; keep
        # it off the event loop so the SSE stream and other requests stay live.
        result = await asyncio.to_thread(permission_delivery.deliver, session, decision)
        if not result.ok:
            code = 409 if result.status in (
                permission_delivery.STATUS_EXPIRED, permission_delivery.STATUS_TERMINAL_ONLY,
                permission_delivery.STATUS_TEXT_CUT,
            ) else 502
            raise HTTPException(code, f"could not deliver decision: {result.status}: {result.detail}")
        return {"ok": True, "decision": decision}

    @app.post("/api/sessions/{session_id}/focus")
    def focus(session_id: str):
        # Brings the session's terminal forward and nothing else - the
        # fallback for prompts that must be answered there. Same token and
        # Origin guard as every other POST.
        session = next((s for s in status_store.get_sessions() if s.session_id == session_id), None)
        if session is None:
            raise HTTPException(404, "session not found")
        if not permission_delivery.focus_terminal(session):
            raise HTTPException(502, "could not start the focus helper for this session")
        return {"ok": True}

    @app.get("/api/memory")
    def memory_view():
        from companion import config as user_config

        profile = memory.get_full_profile()
        workspaces = {}
        for key, val in sorted(profile.items()):
            if key.startswith("workspace_") and val:
                label = user_config.format_workspace_label(key)
                workspaces[label] = [p for p in val.split(", ") if p]
        # "_"-prefixed keys are internal markers, not user-facing profile facts
        hidden = {
            k for k in profile
            if k.startswith(("workspace_", "_")) or k == "last_active_timestamp"
        }
        return {
            "dna": memory.get_dev_dna_profile(),
            "profile": {k: v for k, v in profile.items() if k not in hidden},
            "workspaces": workspaces,
            "facts": memory.get_user_facts(),
            "notes": memory.get_developer_notes(limit=50),
            "excalidraw": knowledge.list_excalidraw_notebooks(),
        }

    @app.get("/api/notes")
    def list_notes(q: str = ""):
        payload = {
            "notes": memory.get_developer_notes(limit=50),
            "excalidraw": knowledge.list_excalidraw_notebooks(),
            "markdown": knowledge.list_markdown_notes(max_files=30),
            "notion_configured": knowledge.is_notion_configured(),
        }
        if q.strip():
            payload["search"] = knowledge.search_all_knowledge(q.strip(), limit=8)
        return payload

    @app.post("/api/notes")
    def create_note(body: NoteIn):
        target = body.target.strip().lower() or "brain"
        note_id = memory.save_developer_note(
            title=body.title.strip(),
            content=body.content.strip(),
            tags=body.tags.strip(),
            source="dashboard",
        )
        ex_res = None
        md_res = None
        if target in ("excalidraw", "all"):
            ex_res = knowledge.add_excalidraw_note(
                content=body.content.strip(),
                title=body.title.strip(),
                page_name=body.excalidraw_page.strip() or "General Notes",
            )
        if target in ("markdown", "md", "all"):
            md_res = knowledge.save_markdown_note(
                title=body.title.strip(),
                content=body.content.strip(),
            )
        return {"ok": True, "id": note_id, "excalidraw": ex_res, "markdown": md_res}

    @app.delete("/api/notes/{note_id}")
    def delete_note(note_id: int):
        if not memory.delete_developer_note(note_id):
            raise HTTPException(404, "note not found")
        return {"ok": True}

    # --- To-do list -------------------------------------------------------
    # Routed through TodoManager rather than memory directly so every change
    # also rewrites the todo.md mirror (what the brain indexes) and, when the
    # server runs inside the widget process, refreshes the widget's panel.
    def _todos():
        from companion.todo import get_todo_manager
        return get_todo_manager()

    @app.get("/api/todos")
    def list_todos():
        manager = _todos()
        manager.carry_over()
        return {"todos": manager.list_todos(), "summary": manager.summary()}

    @app.post("/api/todos")
    def add_todo(body: TodoIn):
        if body.recurrence not in memory.VALID_RECURRENCES:
            raise HTTPException(400, "recurrence must be '', daily, weekdays or weekly")
        todo_id = _todos().add(body.title, project=body.project, recurrence=body.recurrence)
        if todo_id is None:
            raise HTTPException(400, "title is empty")
        return {"ok": True, "id": todo_id}

    @app.post("/api/todos/{todo_id}/complete")
    def complete_todo(todo_id: int):
        if not _todos().complete(todo_id):
            raise HTTPException(404, "todo not found")
        return {"ok": True}

    @app.post("/api/todos/{todo_id}/drop")
    def drop_todo(todo_id: int):
        if not _todos().drop(todo_id):
            raise HTTPException(404, "todo not found")
        return {"ok": True}

    @app.post("/api/todos/{todo_id}/star")
    def star_todo(todo_id: int):
        manager = _todos()
        current = next((t for t in manager.list_todos() if t["id"] == todo_id), None)
        if current is None:
            raise HTTPException(404, "todo not found")
        # Re-starring the current must-win clears it, same as the widget.
        manager.set_must_win(None if current["is_must_win"] else todo_id)
        return {"ok": True}

    @app.post("/api/memory/facts")
    def add_fact(body: FactIn):
        memory.add_user_fact(body.category.strip().lower(), body.fact.strip(), source="dashboard")
        return {"ok": True}

    @app.delete("/api/memory/facts/{fact_id}")
    def delete_fact(fact_id: int):
        if not memory.delete_user_fact(fact_id):
            raise HTTPException(404, "fact not found")
        return {"ok": True}

    @app.get("/api/history")
    def history(days: int = 14):
        return read_history_daily(days=max(1, min(days, 60)))

    # --- Personal OS v1.0 -------------------------------------------------
    # Runs behind the same LocalOnlyGuard as every other Mission Control route.
    # Mirror writes go to companion/data/notes/personal_os/ so agents can read
    # STATE.md directly without calling the API.
    @app.get("/api/os/summary")
    def os_summary():
        active = personal_os.list_projects(state="active", include_stage=True)
        due = personal_os.get_due_for_review()
        plan = personal_os.get_daily_plan()
        inbox = memory.list_pos_ideas(status="inbox")
        outputs = memory.list_pos_outputs(limit=10)
        try:
            live_sessions = status_store.get_sessions()
        except Exception:
            live_sessions = []
        parked_warnings = personal_os.find_parked_session_warnings(live_sessions)
        return {
            "max_active": personal_os.MAX_ACTIVE_PROJECTS,
            "active_projects": active,
            "daily_plan": plan,
            "due": due,
            "inbox_count": len(inbox),
            "recent_outputs": outputs,
            "parked_warnings": parked_warnings,
        }

    @app.get("/api/os/known-projects")
    def os_known_projects():
        try:
            import recent_projects
            recent = recent_projects.discover_recent_projects(limit=20)
        except Exception:
            recent = []
        return {"projects": personal_os.get_known_projects(recent_projects_list=recent)}

    @app.post("/api/os/handoff/draft")
    def os_draft_handoff(body: PosHandoffDraftIn):
        draft = personal_os_llm.draft_handoff(body.project_slug, body.notes)
        return {"ok": True, "draft": draft}

    @app.get("/api/os/review")
    def os_get_review(as_of: str = "", ai: bool = False):
        ctx = personal_os.build_weekly_review_context(as_of=as_of or None)
        due = personal_os.get_due_for_review(as_of=as_of or None)
        summary_md = ctx
        source = "template"
        if ai:
            drafted = personal_os_llm.draft_weekly_review(ctx)
            summary_md = drafted["markdown"]
            source = drafted["source"]
        return {
            "due": due,
            "context_md": ctx,
            "summary_md": summary_md,
            "source": source,
            "recent_reviews": memory.list_pos_reviews(limit=5),
        }

    @app.post("/api/os/review")
    def os_save_review(body: PosReviewIn):
        week_start = body.week_start.strip() or datetime.now().strftime("%Y-%m-%d")
        row = memory.add_pos_review(
            week_start=week_start,
            summary_md=body.summary_md,
            decisions_md=body.decisions_md,
        )
        return {"ok": True, "review": row}

    @app.get("/api/os/projects")
    def os_list_projects(state: str = ""):
        return {"projects": personal_os.list_projects(state=state or None, include_stage=True)}

    @app.post("/api/os/projects")
    def os_upsert_project(body: PosProjectIn):
        try:
            proj = personal_os.upsert_project(
                name=body.name,
                slug=body.slug or None,
                state=body.state,
                lane=body.lane,
                project_type=body.project_type,
                objective=body.objective,
                current_milestone=body.current_milestone,
                repo_path=body.repo_path,
                parked_until=body.parked_until,
                park_reason=body.park_reason,
                swap_out_slug=body.swap_out_slug or None,
            )
        except personal_os.FirewallError as exc:
            raise HTTPException(409, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        personal_os.export_mirrors()
        return {"ok": True, "project": proj}

    @app.patch("/api/os/projects/{slug}/state")
    def os_update_project_state(slug: str, body: PosProjectStateIn):
        try:
            proj = personal_os.set_project_state(
                slug,
                state=body.state,
                parked_until=body.parked_until,
                park_reason=body.park_reason,
                swap_out_slug=body.swap_out_slug or None,
            )
        except personal_os.FirewallError as exc:
            raise HTTPException(409, str(exc))
        except KeyError as exc:
            raise HTTPException(404, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        personal_os.export_mirrors()
        return {"ok": True, "project": proj}

    @app.get("/api/os/ideas")
    def os_list_ideas(status: str = ""):
        return {"ideas": memory.list_pos_ideas(status=status or None)}

    @app.post("/api/os/ideas")
    def os_capture_idea(body: PosIdeaIn):
        problem = body.problem
        value = body.estimated_value
        suggested = body.suggested_project
        source = "manual"
        if body.use_ai:
            active_slugs = [p["slug"] for p in personal_os.list_projects(state="active")]
            triage = personal_os_llm.draft_idea_triage(
                body.title, problem=problem, active_projects=active_slugs
            )
            problem = problem or triage["problem"]
            value = triage["estimated_value"]
            suggested = suggested or triage["suggested_project"]
            source = triage["source"]
        try:
            idea = personal_os.capture_idea(
                body.title,
                problem=problem,
                estimated_value=value,
                suggested_project=suggested,
                parked_until=body.parked_until,
                park_reason=body.park_reason,
            )
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        personal_os.export_mirrors()
        return {"ok": True, "idea": idea, "source": source}

    @app.post("/api/os/ideas/{idea_id}/review")
    def os_review_idea(idea_id: int, body: PosIdeaReviewIn):
        try:
            idea = personal_os.review_idea(
                idea_id,
                status=body.status,
                parked_until=body.parked_until,
                park_reason=body.park_reason,
            )
        except KeyError as exc:
            raise HTTPException(404, str(exc))
        except ValueError as exc:
            raise HTTPException(400, str(exc))
        personal_os.export_mirrors()
        return {"ok": True, "idea": idea}

    @app.post("/api/os/handoff")
    def os_save_handoff(body: PosHandoffIn):
        source = "manual"
        if body.use_ai and body.what_i_was_doing:
            draft = personal_os_llm.draft_handoff(body.project_slug, body.what_i_was_doing)
            source = draft["source"]
            snap = personal_os.save_handoff(
                body.project_slug,
                what_i_was_doing=draft["what_i_was_doing"],
                what_changed=body.what_changed or draft["what_changed"],
                current_state=body.current_state or draft["current_state"],
                blocker=body.blocker or draft["blocker"],
                next_action=body.next_action or draft["next_action"],
                relevant_files=body.relevant_files or draft["relevant_files"],
                resume_cost=draft["resume_cost"],
                mirror_dir=personal_os.DEFAULT_MIRROR_DIR,
            )
        else:
            snap = personal_os.save_handoff(
                body.project_slug,
                what_i_was_doing=body.what_i_was_doing,
                what_changed=body.what_changed,
                current_state=body.current_state,
                blocker=body.blocker,
                next_action=body.next_action,
                relevant_files=body.relevant_files,
                resume_cost=body.resume_cost,
                mirror_dir=personal_os.DEFAULT_MIRROR_DIR,
            )
        return {"ok": True, "snapshot": snap, "source": source}

    @app.get("/api/os/contract/{todo_id}")
    def os_task_contract(todo_id: int, ai: bool = False):
        try:
            contract = personal_os.build_task_contract(todo_id)
        except KeyError as exc:
            raise HTTPException(404, str(exc))
        yaml_text = contract["yaml"]
        source = "template"
        if ai:
            refined = personal_os_llm.draft_task_contract(yaml_text, contract["todo"]["title"])
            yaml_text = refined["yaml"]
            source = refined["source"]
        return {"ok": True, "yaml": yaml_text, "source": source, "state_path": contract["state_path"]}

    @app.get("/api/os/outputs")
    def os_list_outputs(project: str = "", limit: int = 30):
        return {
            "outputs": memory.list_pos_outputs(
                project_slug=personal_os.slugify(project) if project else None,
                limit=max(1, min(limit, 100)),
            )
        }

    @app.post("/api/os/outputs")
    def os_add_output(body: PosOutputIn):
        row = memory.add_pos_output(
            project_slug=personal_os.slugify(body.project_slug),
            activity=body.activity,
            output=body.output,
            outcome=body.outcome,
            impact=body.impact,
        )
        return {"ok": True, "entry": row}

    return app


def get_port():
    try:
        return int(os.environ.get("RAFIQ_DASHBOARD_PORT", DEFAULT_PORT))
    except ValueError:
        return DEFAULT_PORT


def port_is_free(port):
    """Asked before building the whole app again on every retry."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as probe:
        try:
            probe.bind(("127.0.0.1", port))
        except OSError:
            return False
    return True


def start_in_thread(port=None, log=None, keep_trying=False, serve_while=None):
    """Starts the server on a daemon thread. Never raises: if the port is
    busy or uvicorn fails, the widget keeps running without the dashboard.

    `keep_trying` waits for the port instead: the widget being replaced still
    has it for a moment, and a Console opened while Rafiq was off has it for as
    long as he stays off. That window passes `serve_while`, and gives the port
    back when it turns false: only the widget knows the day's counts."""
    import uvicorn

    port = port or get_port()

    def _serve():
        config = uvicorn.Config(
            create_app(port=port),
            host="127.0.0.1",
            port=port,
            log_config=None,  # pythonw has no stdout; default logging would crash
            access_log=False,
            lifespan="off",
        )
        server = uvicorn.Server(config)
        server.install_signal_handlers = lambda: None
        if serve_while is not None:
            threading.Thread(target=_stop_when_done, args=(server,), daemon=True).start()
        try:
            server.run()
        except SystemExit:
            # How uvicorn reports that it couldn't bind.
            pass

    def _stop_when_done(server):
        while serve_while():
            time.sleep(PORT_RETRY_SECONDS)
        # Forced, because an open page's event stream never ends by itself.
        server.should_exit = server.force_exit = True

    def _run():
        try:
            memory.init_db()
            while True:
                may_serve = serve_while is None or serve_while()
                if not keep_trying or (may_serve and port_is_free(port)):
                    if log:
                        log(f"Mission Control serving on http://127.0.0.1:{port}")
                    _serve()
                    if log:
                        log("Mission Control server exited (port busy?)")
                if not keep_trying:
                    return
                time.sleep(PORT_RETRY_SECONDS)
        except Exception as e:
            if log:
                log(f"Mission Control failed: {e}")

    t = threading.Thread(target=_run, daemon=True, name="RafiqDashboardThread")
    t.start()
    return t


if __name__ == "__main__":
    import uvicorn

    memory.init_db()
    uvicorn.run(create_app(port=get_port()), host="127.0.0.1", port=get_port())
