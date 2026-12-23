"""Session learner: fills Rafiq's developer brain from finished work sessions.

Every minute it looks for Claude Code / Antigravity transcripts that have gone
quiet, has the LOCAL Ollama model summarize what happened since the last
summary, and saves the result to SQLite (developer_notes, which the knowledge
search already reads) and to the user's Obsidian vault. No paid tokens: the
only model it can reach is llm.query_rafiq -> local Ollama.

Design choices worth knowing before changing anything:
- It scans transcript files instead of listening to hooks. Hooks run on every
  tool call and must stay stdlib-only and instant; the transcripts already hold
  everything needed, so no hook changed.
- A "burst" ends when the transcript has been quiet for idle_minutes AND the
  widget's status file does not say running/permission (a long Bash command
  leaves the transcript untouched while the session is very much alive).
- Progress is a byte offset per transcript, so each summary only covers what
  came after the previous one. The offset moves in the SAME SQLite transaction
  that inserts the note: a crash between the two can neither lose a burst nor
  note it twice.
- Only one burst is summarized per tick so a backlog never pins the GPU.
"""

import json
import logging
import os
from pathlib import Path
import re
import sqlite3
import threading
import time

from companion import config as user_config
from companion import session_parsers as parsers
from companion import session_scrub, session_vault
from companion.brain import llm, memory, note_sources

logger = logging.getLogger("rafiq.session_learner")

ENABLED_AT_KEY = "_session_learner_enabled_at"
TICK_SECONDS = 60
FIRST_TICK_DELAY_SECONDS = 30
MAX_EXAMINED_PER_TICK = 25
LLM_RETRY_SECONDS = 600
LIVE_STATUS_MAX_AGE_SECONDS = 15 * 60
LIVE_STATUSES = ("running", "permission")

SUMMARY_NUM_CTX = 8192
# 700 leaves room for a 200-word answer even if a model still thinks a little;
# a reply that hits the cap (done_reason == "length") is never saved, it is
# retried once with the larger budget.
SUMMARY_NUM_PREDICT = 700
SUMMARY_NUM_PREDICT_RETRY = 1400
SUMMARY_TEMPERATURE = 0.2
TITLE_MAX_WORDS = 8
TITLE_MAX_CHARS = 80

RESULT_DISABLED = "disabled"
RESULT_NOTHING = "nothing"
RESULT_SUMMARIZED = "summarized"
RESULT_LLM_DOWN = "llm_unavailable"
RESULT_FAILED = "failed"

SYSTEM_PROMPT = (
    "You write a short entry for a developer's personal knowledge base from a digest "
    "of one burst of their coding session. The digest lists the tool, project, the "
    "user's requests, files edited, program names run and the assistant's latest notes.\n\n"
    "Reply in markdown. The FIRST line must be exactly `TITLE: <at most 8 words>`. Then "
    "these sections, each as a bold label on its own line followed by short bullets, and "
    "omit any section you have nothing real to say about:\n"
    "**Worked on**\n**Files**\n**Decisions**\n**Gotchas**\n\n"
    "Rules: use only facts present in the digest and invent nothing; do not guess what "
    "a file contains; keep it under 200 words; NEVER reproduce secrets, API keys, tokens, "
    "passwords or credentials, even if they appear in the digest."
)

_TITLE_LINE = re.compile(r"^\W*TITLE\s*:\s*(.+)$", re.IGNORECASE)
_TITLE_NOISE = re.compile(r"[#*`_\[\]]")


# =============================================================================
# Discovery and readiness
# =============================================================================

def discover_transcripts(tools, home=None):
    """Top-level transcript files for the enabled tools.

    Claude: ~/.claude/projects/<slug>/<sessionId>.jsonl, never the subagents/
    subfolders (their work is already described in the parent's transcript).
    Antigravity: only logs/transcript.jsonl - transcript_full.jsonl repeats it
    and chunks/ holds raw fragments.
    """
    home_dir = Path(home) if home is not None else Path.home()
    found = []
    if parsers.TOOL_CLAUDE in tools:
        projects = home_dir / ".claude" / "projects"
        for path in sorted(projects.glob("*/*.jsonl")):
            found.append({"tool": parsers.TOOL_CLAUDE, "session_id": path.stem, "path": path})
    if parsers.TOOL_ANTIGRAVITY in tools:
        brain = home_dir / ".gemini" / "antigravity" / "brain"
        pattern = "*/.system_generated/logs/transcript.jsonl"
        for path in sorted(brain.glob(pattern)):
            conversation = path.parents[2].name
            found.append({"tool": parsers.TOOL_ANTIGRAVITY, "session_id": conversation, "path": path})
    return found


def is_ready(mtime, size, state, now, idle_seconds, enabled_at, is_live):
    """Whether a transcript has an unsummarized burst that has gone quiet."""
    if mtime < enabled_at:
        return False  # nothing in it can be newer than the moment we were enabled
    if now - mtime < idle_seconds or is_live:
        return False
    if state is None or size < state["progress"]:
        return True
    # Compared on mtime rather than size: a half-written last line leaves size
    # above the offset forever, which would otherwise re-open the file each tick.
    return mtime > state["last_mtime"]


def derive_title(answer_title, burst, project=""):
    cleaned = _TITLE_NOISE.sub("", answer_title or "").strip()
    # The note title is "<project>: <title>"; a model that already put the
    # project in its title would otherwise produce "HireHoo: HireHoo: ...".
    if project:
        prefix = re.compile(r"^\s*" + re.escape(project) + r"\s*[:\-\u2013\u2014]+\s*", re.IGNORECASE)
        while prefix.match(cleaned):
            cleaned = prefix.sub("", cleaned, count=1)
    if not cleaned and burst.prompts:
        cleaned = burst.prompts[0][1]
    words = cleaned.split()[:TITLE_MAX_WORDS]
    return " ".join(words)[:TITLE_MAX_CHARS] or "Coding session"


def parse_summary(answer, burst, project=""):
    """(title, body) from the model's reply, or None if there is no usable body.

    The reply is scrubbed and sanitized first so neither a leaked secret nor
    an image/iframe the model decided to emit can reach any file."""
    text = session_scrub.sanitize_output(answer)
    title = ""
    kept = []
    for line in text.splitlines():
        match = _TITLE_LINE.match(line) if not title else None
        if match:
            title = match.group(1)
        elif line.strip() or kept:
            kept.append(line)
    body = "\n".join(kept).strip()
    if not body:
        return None
    return derive_title(title, burst, project), body


# =============================================================================
# The learner
# =============================================================================

class SessionLearner:
    def __init__(
        self, db_path=None, config_path=None, home=None, status_dir=None, appdata=None,
        llm_module=None, clock=time.time,
    ):
        self.db_path = Path(db_path) if db_path is not None else memory.DB_PATH
        self.config_path = config_path
        self.home = home
        self.appdata = appdata
        self.llm = llm_module or llm
        self.clock = clock
        self.status_dir = Path(status_dir) if status_dir is not None else _default_status_dir()
        self._retry_after = {}
        self._warned = set()
        self._db_backoff_until = 0.0

    # -- config / settings -------------------------------------------------

    def _config(self):
        cfg = user_config.load_raw_config(self.config_path)
        return cfg, note_sources.session_summary_settings(cfg)

    def _enabled_at(self):
        """Epoch the learner was first enabled; recorded once, then never moved."""
        stored = memory.get_profile_value(ENABLED_AT_KEY, db_path=self.db_path)
        try:
            return float(stored)
        except (TypeError, ValueError):
            now = self.clock()
            memory.set_profile_value(ENABLED_AT_KEY, now, db_path=self.db_path)
            return now

    def _is_live(self, session_id):
        try:
            data = json.loads((self.status_dir / f"{session_id}.json").read_text(encoding="utf-8"))
        except (OSError, ValueError):
            return False  # status files are deleted after 15 min idle: absent is fine
        if not isinstance(data, dict) or data.get("status") not in LIVE_STATUSES:
            return False
        updated = data.get("updatedAt")
        return isinstance(updated, (int, float)) and self.clock() - updated < LIVE_STATUS_MAX_AGE_SECONDS

    # -- tick --------------------------------------------------------------

    def tick(self):
        """One scan. Returns a RESULT_* string (used by tests and logging)."""
        cfg, settings = self._config()
        if not settings["enabled"]:
            return RESULT_DISABLED
        now = self.clock()
        if now < self._db_backoff_until:
            return RESULT_NOTHING
        try:
            memory.init_db(self.db_path)
            enabled_at = self._enabled_at()
            states = self._load_states()
            self._forget_missing(states)
        except sqlite3.Error as exc:
            self._back_off_database(exc)
            return RESULT_FAILED
        idle_seconds = settings["idle_minutes"] * 60

        ready = []
        for item in discover_transcripts(settings["tools"], self.home):
            try:
                stat = item["path"].stat()
            except OSError:
                continue
            state = states.get(item["session_id"])
            live = self._is_live(item["session_id"]) if now - stat.st_mtime >= idle_seconds else False
            if is_ready(stat.st_mtime, stat.st_size, state, now, idle_seconds, enabled_at, live):
                ready.append((stat.st_mtime, item))
        ready.sort(key=lambda pair: pair[0])

        for _, item in ready[:MAX_EXAMINED_PER_TICK]:
            try:
                result = self._process(item, cfg, settings, enabled_at, states.get(item["session_id"]))
            except sqlite3.Error as exc:
                self._back_off_database(exc)
                return RESULT_FAILED
            except Exception:
                # One broken transcript must not starve the rest of the queue.
                logger.exception("session learner failed on %s", item["path"])
                continue
            # Any burst that reached the model ends the tick, success or not,
            # so a failing model can never be hit 25 times in one minute.
            if result in (RESULT_SUMMARIZED, RESULT_LLM_DOWN, RESULT_FAILED):
                return result
        return RESULT_NOTHING

    def _warn_once(self, key, message, *args):
        """Logs a recurring condition at WARNING once, then at DEBUG, so a
        missing model doesn't write a traceback every few minutes forever."""
        if key in self._warned:
            logger.debug(message, *args)
            return
        self._warned.add(key)
        logger.warning(message, *args)

    def _back_off_database(self, exc):
        self._db_backoff_until = self.clock() + LLM_RETRY_SECONDS
        self._warn_once("database", "session learner cannot use the brain database (%s); pausing", exc)

    def _forget_missing(self, states):
        gone = [sid for sid, s in states.items() if not Path(s["transcript_path"]).exists()]
        if not gone:
            return
        conn = memory.get_connection(self.db_path)
        try:
            with conn:
                conn.executemany("DELETE FROM session_learn_state WHERE session_id = ?", [(g,) for g in gone])
        finally:
            conn.close()
        for sid in gone:
            states.pop(sid, None)

    def _load_states(self):
        conn = memory.get_connection(self.db_path)
        try:
            rows = conn.execute("SELECT * FROM session_learn_state").fetchall()
        finally:
            conn.close()
        return {row["session_id"]: dict(row) for row in rows}

    # -- one transcript ----------------------------------------------------

    def _process(self, item, cfg, settings, enabled_at, state):
        path, session_id, tool = item["path"], item["session_id"], item["tool"]
        try:
            stat = path.stat()
            offset = state["progress"] if state else 0
            if state and (stat.st_size < offset or not parsers.fingerprint_matches(path, state["fingerprint"])):
                offset = 0  # rewritten or replaced: rely on prompt-key dedupe instead
            fingerprint = parsers.fingerprint(path)
            lines, new_offset = parsers.read_new_lines(path, offset)
        except OSError:
            logger.warning("could not read transcript %s", path, exc_info=True)
            return RESULT_NOTHING

        seen_conn = memory.get_connection(self.db_path)
        try:
            def is_seen(key):
                return seen_conn.execute(
                    "SELECT 1 FROM session_learn_seen WHERE prompt_key = ?", (key,)
                ).fetchone() is not None

            if tool == parsers.TOOL_CLAUDE:
                burst = parsers.parse_claude_lines(lines, enabled_at, is_seen)
            else:
                burst = parsers.parse_antigravity_lines(
                    lines, enabled_at, is_seen, conversation_id=session_id, rereading=offset == 0,
                )
        finally:
            seen_conn.close()

        progress = {
            "session_id": session_id, "tool": tool, "path": str(path), "offset": new_offset,
            "fingerprint": fingerprint, "mtime": stat.st_mtime,
        }
        if not parsers.has_content(burst) or parsers.is_trivial(burst):
            self._commit(progress, burst.prompt_keys)
            return RESULT_NOTHING
        if self._retry_after.get(session_id, 0) > self.clock():
            return RESULT_NOTHING
        if not self.llm.is_ollama_available():
            return RESULT_LLM_DOWN
        model = self._resolve_model(settings)
        if model is None:
            return RESULT_LLM_DOWN

        fallback_project = note_sources._claude_project_label(path.parent.name) if tool == parsers.TOOL_CLAUDE else "Antigravity"
        project = parsers.project_label(burst, fallback_project)
        backoff = self.clock() + LLM_RETRY_SECONDS
        summary = self._summarize(burst, tool, project, model)
        if summary is None:
            self._retry_after[session_id] = backoff
            return RESULT_FAILED
        title, body = summary
        try:
            self._save(progress, burst, tool, project, title, body, cfg)
        except Exception as exc:
            # The model already ran; don't re-run it every minute against a DB
            # that is read-only or locked (or any other save failure).
            self._retry_after[session_id] = backoff
            if isinstance(exc, sqlite3.Error):
                self._back_off_database(exc)
            else:
                logger.exception("could not save session summary for %s", path)
            return RESULT_FAILED
        self._retry_after.pop(session_id, None)
        self._warned.clear()
        logger.info("session summary saved: %s: %s", project, title)
        return RESULT_SUMMARIZED

    def _resolve_model(self, settings):
        """An installed model: configured, else RAFIQ_CHAT_MODEL / the chat
        default if pulled, else the first pulled non-embedding model.

        The default (llama3.1:8b) 404s on a machine that only pulled something
        else, and is_ollama_available() cannot tell. Only this learner falls
        back; Rafiq chat's own model choice is deliberately left alone."""
        preferred = settings.get("model") or self.llm.DEFAULT_CHAT_MODEL
        model = self.llm.resolve_installed_model(preferred)
        if model is None:
            self._warn_once("no_model", "session summaries paused: Ollama has no usable chat model pulled")
        elif model != preferred:
            self._warn_once(
                "fallback_model", "session summaries are using installed model %s (%s is not pulled)", model, preferred
            )
        return model

    def _summarize(self, burst, tool, project, model):
        digest = session_scrub.scrub(parsers.build_digest(burst, tool, project))
        for num_predict in (SUMMARY_NUM_PREDICT, SUMMARY_NUM_PREDICT_RETRY):
            try:
                answer, done_reason = self.llm.query_rafiq(
                    SYSTEM_PROMPT, digest, task_type="chat", model_override=model,
                    temperature=SUMMARY_TEMPERATURE, num_predict=num_predict, num_ctx=SUMMARY_NUM_CTX,
                    think=False, with_meta=True,
                )
            except Exception as exc:
                self._warn_once("model_call", "session summary model call failed (%s); will retry later", exc)
                return None
            if done_reason == "length":
                continue  # cut off by the token cap: never save a half-written note
            return parse_summary(answer, burst, project)
        self._warn_once("truncated", "session summary kept hitting the token cap; will retry later")
        return None

    # -- saving ------------------------------------------------------------

    def _save(self, progress, burst, tool, project, title, body, cfg):
        # first_ts is the earliest timestamp in the burst and never the wall clock,
        # so a retry derives the same note name (see session_vault.note_path).
        start = session_vault.local_time(burst.first_ts)
        self._write_vault(cfg, tool, project, title, body, progress["session_id"], start)
        label = parsers.TOOL_LABELS.get(tool, tool)
        content = f"{label} session in {project} on {start:%Y-%m-%d}\n\n{body}"
        tags = ",".join(("session-summary", tool, project.replace(",", " ")))
        self._commit(progress, burst.prompt_keys, note=(f"{project}: {title}", content, tags, f"session:{tool}"))

    def _write_vault(self, cfg, tool, project, title, body, session_id, start):
        """Vault write failures are logged, not fatal: SQLite is the primary
        brain, and a locked or unwritable vault must not stop learning."""
        vault = session_vault.resolve_vault(cfg, self.appdata)
        if vault is None:
            return
        try:
            path = session_vault.note_path(vault, cfg, project, start, session_id)
            text = session_vault.render_note(f"{project}: {title}", body, tool, project, session_id, start)
            session_vault.write_note(vault, path, text)
        except (OSError, ValueError):
            logger.warning("could not write session note to the vault", exc_info=True)

    def _commit(self, progress, prompt_keys, note=None):
        """Note + seen prompts + progress in ONE transaction (see module doc)."""
        conn = memory.get_connection(self.db_path)
        try:
            with conn:
                if note is not None:
                    conn.execute(
                        "INSERT INTO developer_notes (title, content, tags, source, updated_at) "
                        "VALUES (?, ?, ?, ?, CURRENT_TIMESTAMP)",
                        note,
                    )
                conn.executemany(
                    "INSERT OR IGNORE INTO session_learn_seen (prompt_key) VALUES (?)",
                    [(key,) for key in prompt_keys],
                )
                self._upsert_state(conn, progress, summarized=note is not None)
        finally:
            conn.close()

    @staticmethod
    def _upsert_state(conn, progress, summarized):
        conn.execute(
            """
            INSERT INTO session_learn_state
                (session_id, tool, transcript_path, progress, fingerprint, last_mtime, last_summary_at)
            VALUES (?, ?, ?, ?, ?, ?, CASE WHEN ? THEN CURRENT_TIMESTAMP END)
            ON CONFLICT(session_id) DO UPDATE SET
                tool = excluded.tool,
                transcript_path = excluded.transcript_path,
                progress = excluded.progress,
                fingerprint = excluded.fingerprint,
                last_mtime = excluded.last_mtime,
                last_summary_at = COALESCE(excluded.last_summary_at, session_learn_state.last_summary_at)
            """,
            (
                progress["session_id"], progress["tool"], progress["path"], progress["offset"],
                progress["fingerprint"], progress["mtime"], 1 if summarized else 0,
            ),
        )


# =============================================================================
# Runtime
# =============================================================================

def _default_status_dir():
    try:
        import status_store
        return status_store.STATUS_DIR
    except ImportError:
        return Path(os.environ.get("STATUS_DIR", Path.home() / ".claude" / "widget-status"))


def start_in_thread(learner=None, stop_event=None):
    """Runs the learner on a daemon thread; nothing it does can reach the UI."""
    learner = learner or SessionLearner()
    stop = stop_event or threading.Event()

    def _loop():
        if stop.wait(FIRST_TICK_DELAY_SECONDS):
            return
        while True:
            try:
                learner.tick()
            except Exception:
                logger.exception("session learner tick failed")
            if stop.wait(TICK_SECONDS):
                return

    thread = threading.Thread(target=_loop, daemon=True, name="RafiqSessionLearner")
    thread.start()
    return thread
