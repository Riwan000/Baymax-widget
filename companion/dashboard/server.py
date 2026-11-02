"""FastAPI backend for Baymax Mission Control.

Runs inside the always-on widget daemon (app.py) on a background thread, so it
shares the same live health_manager instance as the tray, avatar and Telegram
bot. The API can approve tool calls - i.e. run arbitrary commands on this
machine - so binding to 127.0.0.1 is not enough on its own: any web page the
user visits can still send requests to localhost, and DNS rebinding lets a
hostile page read the responses. LocalOnlyGuard therefore enforces, on every
request:
  - a Host allow-list (127.0.0.1:<port>, localhost:<port>), which is what
    defeats DNS rebinding (the browser sends the attacker's hostname);
  - a per-launch random token on every route except / and /api/ping, sent as
    the X-Baymax-Token header (or ?token= for /api/events only, because
    EventSource cannot set headers). It reaches the real UI by being injected
    into index.html, which only a correct-Host request can load;
  - for state-changing methods, a present Origin header must be ours.

Endpoints:
    GET  /                              Mission Control UI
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
import csv
import hmac
from collections import OrderedDict
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import secrets
import sys
import threading
from urllib.parse import parse_qs

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import HTMLResponse, JSONResponse, StreamingResponse
from pydantic import BaseModel, Field

import permission_delivery
import status_store
from companion.brain import memory
from companion.dashboard import DEFAULT_PORT
from companion.health.sensor import health_manager

STATIC_DIR = Path(__file__).resolve().parent / "static"
SSE_INTERVAL_SECONDS = 1.0

TOKEN_HEADER = "x-baymax-token"
TOKEN_QUERY_PARAM = "token"
TOKEN_PLACEHOLDER = "__BAYMAX_TOKEN__"
# Deny by default: everything needs the token except these exact paths. The
# index has to be reachable to hand the token out; ping lets app_window.py (a
# separate process with no token) probe liveness and returns nothing private.
TOKEN_EXEMPT_PATHS = frozenset({"/", "/api/ping"})
QUERY_TOKEN_PATHS = frozenset({"/api/events"})
SAFE_METHODS = frozenset({"GET", "HEAD", "OPTIONS"})
INDEX_SECURITY_HEADERS = {
    "Cache-Control": "no-store",
    # The page carries the token and approve buttons: no framing (clickjacking)
    # and no Referer leaking it anywhere.
    "X-Frame-Options": "DENY",
    "Content-Security-Policy": "frame-ancestors 'none'",
    "Referrer-Policy": "no-referrer",
}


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


# --- Serializers -------------------------------------------------------------

def session_to_dict(s):
    return {
        "id": s.session_id,
        "project": s.project,
        "tool": s.tool or "claude",
        "tool_label": "Google Antigravity" if s.tool == "antigravity" else "Claude Code",
        "status": s.display_status,
        "task": s.task or s.prompt or "",
        "current_tool": s.current_tool,
        "current_tool_detail": s.current_tool_detail,
        "alert": s.alert_full or s.alert,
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
    return {
        "time": datetime.now().isoformat(timespec="seconds"),
        "sessions": get_sessions_payload(),
        "vitals": health_manager.get_health_summary(),
        "openrouter": openrouter_data,
    }


def read_history_daily(days=14, csv_path=None):
    """Aggregates history.csv into per-day prompt counts and agent time."""
    path = Path(csv_path) if csv_path else status_store.HISTORY_CSV_PATH
    today = datetime.now().date()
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
    return {"daily": list(buckets.values()), "top_projects": [{"project": p, "prompts": n} for p, n in top]}


# --- Request guard -----------------------------------------------------------

def allowed_hosts(port):
    hosts = {f"127.0.0.1:{port}", f"localhost:{port}"}
    if port == 80:
        hosts |= {"127.0.0.1", "localhost"}
    return frozenset(hosts)


def allowed_origins(port):
    return frozenset(f"http://{h}" for h in allowed_hosts(port))


class LocalOnlyGuard:
    """Pure ASGI middleware (not BaseHTTPMiddleware, which buffers and breaks
    the SSE stream's disconnect handling). See the module docstring for why
    each check exists."""

    def __init__(self, app, port, token):
        self.app = app
        self.hosts = allowed_hosts(port)
        self.origins = allowed_origins(port)
        self.token = token.encode("utf-8")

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
        supplied = headers.get(TOKEN_HEADER, [""])[0]
        if not supplied and path in QUERY_TOKEN_PATHS:
            query = parse_qs((scope.get("query_string") or b"").decode("latin-1"))
            supplied = (query.get(TOKEN_QUERY_PARAM) or [""])[0]
        if not supplied or not hmac.compare_digest(supplied.encode("utf-8"), self.token):
            return 401, "missing or invalid token"
        return None


def render_index(token):
    html = (STATIC_DIR / "index.html").read_text(encoding="utf-8")
    return html.replace(TOKEN_PLACEHOLDER, token)


# --- App ---------------------------------------------------------------------

def create_app(port=None, token=None):
    """`token` defaults to a fresh random value per launch; it is never
    persisted, so a leaked one dies with the process. Exposed on app.state
    for tests and in-process callers."""
    port = port or get_port()
    token = token or secrets.token_urlsafe(32)
    app = FastAPI(
        title="Baymax Mission Control", docs_url=None, redoc_url=None, openapi_url=None
    )
    app.state.port = port
    app.state.token = token
    app.add_middleware(LocalOnlyGuard, port=port, token=token)

    @app.get("/")
    def index():
        return HTMLResponse(render_index(token), headers=INDEX_SECURITY_HEADERS)

    @app.get("/api/ping")
    def ping():
        return {"ok": True, "service": "baymax-mission-control"}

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
        # deliver() waits up to ~2s for the hook to pick the answer up; keep
        # it off the event loop so the SSE stream and other requests stay live.
        result = await asyncio.to_thread(permission_delivery.deliver, session, decision)
        if not result.ok:
            code = 409 if result.status in (
                permission_delivery.STATUS_EXPIRED, permission_delivery.STATUS_TERMINAL_ONLY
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
        profile = memory.get_full_profile()
        workspaces = {}
        for key, label in (
            ("workspace_main_projects", "Projects"),
            ("workspace_claude_space", "Claude_space"),
            ("workspace_new_things", "new-things"),
            ("workspace_research_papers", "research paper"),
        ):
            if profile.get(key):
                workspaces[label] = [p for p in profile[key].split(", ") if p]
        hidden = {k for k in profile if k.startswith("workspace_") or k == "last_active_timestamp"}
        return {
            "dna": memory.get_dev_dna_profile(),
            "profile": {k: v for k, v in profile.items() if k not in hidden},
            "workspaces": workspaces,
            "facts": memory.get_user_facts(),
        }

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

    return app


def get_port():
    try:
        return int(os.environ.get("BAYMAX_DASHBOARD_PORT", DEFAULT_PORT))
    except ValueError:
        return DEFAULT_PORT


def start_in_thread(port=None, log=None):
    """Starts the server on a daemon thread. Never raises: if the port is
    busy or uvicorn fails, the widget keeps running without the dashboard."""
    import uvicorn

    port = port or get_port()

    def _run():
        try:
            memory.init_db()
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
            if log:
                log(f"Mission Control serving on http://127.0.0.1:{port}")
            server.run()
            if log:
                log("Mission Control server exited (port busy?)")
        except Exception as e:
            if log:
                log(f"Mission Control failed: {e}")

    t = threading.Thread(target=_run, daemon=True, name="BaymaxDashboardThread")
    t.start()
    return t


if __name__ == "__main__":
    import uvicorn

    memory.init_db()
    uvicorn.run(create_app(port=get_port()), host="127.0.0.1", port=get_port())
