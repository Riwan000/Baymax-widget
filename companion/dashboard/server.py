"""FastAPI backend for Baymax Mission Control.

Runs inside the always-on widget daemon (app.py) on a background thread, so it
shares the same live health_manager instance as the tray, avatar and Telegram
bot. Binds to 127.0.0.1 only: the API can approve tool calls, so it must never
be reachable from the network without authentication.

Endpoints:
    GET  /                              Mission Control UI
    GET  /api/ping                      liveness probe (used by the app window)
    GET  /api/snapshot                  sessions + health in one payload
    GET  /api/events                    Server-Sent Events stream of snapshots (1s)
    GET  /api/health                    vitals, sleep history, fatigue history
    POST /api/health/water              log one glass of water
    POST /api/health/fatigue            {"score": 1-10}
    GET  /api/sessions                  live Antigravity / Claude Code sessions
    POST /api/sessions/{id}/permission  {"decision": "allow" | "deny"}
    GET  /api/memory                    developer DNA, profile, learned facts
    POST /api/memory/facts              {"category": str, "fact": str}
    DELETE /api/memory/facts/{id}
    GET  /api/history                   daily prompt/duration totals from history.csv
"""

import asyncio
import csv
from collections import OrderedDict
from datetime import datetime, timedelta
import json
import os
from pathlib import Path
import subprocess
import sys
import threading

PROJECT_ROOT = Path(__file__).resolve().parent.parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from fastapi import FastAPI, HTTPException, Request
from fastapi.responses import FileResponse, StreamingResponse
from pydantic import BaseModel, Field

import status_store
from companion.brain import memory
from companion.dashboard import DEFAULT_PORT
from companion.health.sensor import health_manager

STATIC_DIR = Path(__file__).resolve().parent / "static"
SEND_PERM_SCRIPT = PROJECT_ROOT / "send_permission.ps1"
SSE_INTERVAL_SECONDS = 1.0


class FatigueIn(BaseModel):
    score: int = Field(ge=1, le=10)


class PermissionIn(BaseModel):
    decision: str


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
    return {
        "time": datetime.now().isoformat(timespec="seconds"),
        "sessions": get_sessions_payload(),
        "vitals": health_manager.get_health_summary(),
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


def send_permission(session, decision):
    """Delivers an approve/deny decision the same way the desktop popup does."""
    if session.tool == "antigravity":
        rpath = status_store.STATUS_DIR / f"_perm_response_{session.session_id}.json"
        rpath.write_text(json.dumps({"decision": decision}), encoding="utf-8")
        return True

    if not SEND_PERM_SCRIPT.exists() or not session.shell_pid:
        return False
    subprocess.Popen(
        [
            "powershell.exe", "-NoProfile", "-ExecutionPolicy", "Bypass",
            "-File", str(SEND_PERM_SCRIPT),
            "-ShellPid", str(session.shell_pid),
            "-Answer", "y" if decision == "allow" else "n",
        ],
        creationflags=getattr(subprocess, "CREATE_NO_WINDOW", 0),
    )
    return True


# --- App ---------------------------------------------------------------------

def create_app():
    app = FastAPI(title="Baymax Mission Control", docs_url=None, redoc_url=None)

    @app.get("/")
    def index():
        return FileResponse(STATIC_DIR / "index.html", headers={"Cache-Control": "no-store"})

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

    @app.post("/api/sessions/{session_id}/permission")
    def permission(session_id: str, body: PermissionIn):
        decision = body.decision.lower()
        if decision not in ("allow", "deny"):
            raise HTTPException(400, "decision must be 'allow' or 'deny'")
        session = next((s for s in status_store.get_sessions() if s.session_id == session_id), None)
        if session is None:
            raise HTTPException(404, "session not found")
        if session.display_status != "permission":
            raise HTTPException(409, "session is not waiting for permission")
        if not send_permission(session, decision):
            raise HTTPException(500, "could not deliver decision")
        return {"ok": True, "decision": decision}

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
                create_app(),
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
    uvicorn.run(create_app(), host="127.0.0.1", port=get_port())
