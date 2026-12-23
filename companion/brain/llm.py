"""Local Ollama client & dual-model router for Rafiq.

Routes healthcare & dialogue queries to conversational models (llama3.1:8b / phi3)
and code triage to reasoning/code models (deepseek-r1:latest / qwen).
Includes auto-fallback to OpenRouter free models if enabled.
"""

import json
import os
from typing import Any, Dict, List, Optional
import urllib.error
import urllib.request

# Use 127.0.0.1 instead of localhost: on Windows, urllib tries IPv6 ::1 first
# and waits ~2s for refusal before falling back to IPv4 on every Ollama call.
OLLAMA_BASE_URL = (
    os.environ.get("OLLAMA_BASE_URL")
    or os.environ.get("OLLAMA_HOST")
    or "http://127.0.0.1:11434"
).rstrip("/")

# Defaults for local Ollama; override with RAFIQ_CHAT_MODEL / RAFIQ_CODE_MODEL.
# Using the same model for chat and code avoids 15-20s VRAM swaps by default.
DEFAULT_CHAT_MODEL = os.environ.get("RAFIQ_CHAT_MODEL", "llama3.1:8b")
DEFAULT_CODE_MODEL = os.environ.get("RAFIQ_CODE_MODEL", DEFAULT_CHAT_MODEL)
DEEP_REASONING_MODEL = os.environ.get("RAFIQ_REASONING_MODEL", "deepseek-r1:latest")
# Moderate keep_alive avoids 5m cold reloads during active chats while still
# freeing ~5 GB VRAM automatically when idle or launching GPU-heavy apps.
DEFAULT_KEEP_ALIVE = os.environ.get("RAFIQ_KEEP_ALIVE", "15m")
DEFAULT_CHAT_MAX_TOKENS = int(os.environ.get("RAFIQ_MAX_TOKENS", "320"))
DEFAULT_CODE_MAX_TOKENS = int(os.environ.get("RAFIQ_CODE_MAX_TOKENS", "512"))
DEFAULT_TIMEOUT = 180


def is_ollama_available(base_url: str = OLLAMA_BASE_URL) -> bool:
    """Checks if local Ollama daemon is reachable."""
    try:
        req = urllib.request.Request(f"{base_url}/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=1.5) as resp:
            return resp.status == 200
    except Exception:
        return False


def get_available_local_models(base_url: str = OLLAMA_BASE_URL) -> List[str]:
    """Returns the names of all models pulled in local Ollama."""
    try:
        req = urllib.request.Request(f"{base_url}/api/tags", method="GET")
        with urllib.request.urlopen(req, timeout=2.0) as resp:
            data = json.loads(resp.read().decode("utf-8"))
            return [m.get("name", "") for m in data.get("models", [])]
    except Exception:
        return []


def resolve_installed_model(preferred=None, installed=None):
    """Picks a model that is actually pulled, or None when none can be used.

    is_ollama_available() only proves the daemon answers; the default
    llama3.1:8b 404s on a machine that only pulled something else. The preferred
    model wins when installed (a bare name also matches its ':latest' tag),
    otherwise the first installed model that is not an embedding model.
    """
    names = list(installed) if installed is not None else get_available_local_models()
    names = [n for n in names if n]
    if preferred:
        wanted = preferred if ":" in preferred else f"{preferred}:latest"
        for name in names:
            if name == preferred or name == wanted:
                return name
    for name in names:
        if "embed" not in name.lower():
            return name
    return None


def query_ollama_full(
    messages,
    model=DEFAULT_CHAT_MODEL,
    temperature=0.7,
    base_url=OLLAMA_BASE_URL,
    timeout=DEFAULT_TIMEOUT,
    keep_alive=DEFAULT_KEEP_ALIVE,
    num_predict=None,
    num_ctx=None,
    think=None,
):
    """Synchronous call to Ollama /api/chat. Returns (text, done_reason).

    num_ctx is only sent when given: Ollama's default window (2048-4096) silently
    drops the oldest text, which for a long prompt is the system prompt, so
    callers that send big inputs (session summaries) must raise it explicitly.

    think=False turns off a reasoning model's hidden thinking. Without it a
    qwen3 model spends the whole num_predict budget thinking and the visible
    answer is cut mid-word (done_reason == "length"). A model/server that
    rejects the field with HTTP 400 is retried once without it.
    """
    options = {
        "temperature": temperature,
    }
    if num_predict is not None:
        options["num_predict"] = num_predict
    if num_ctx is not None:
        options["num_ctx"] = num_ctx

    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "keep_alive": keep_alive,
        "options": options,
    }
    if think is not None:
        payload["think"] = think

    try:
        result = _post_chat(payload, base_url, timeout)
    except urllib.error.HTTPError as e:
        if think is None or e.code != 400:
            raise ConnectionError(f"Failed to connect to local Ollama at {base_url}: {e}")
        payload.pop("think")
        try:
            result = _post_chat(payload, base_url, timeout)
        except urllib.error.URLError as e2:
            raise ConnectionError(f"Failed to connect to local Ollama at {base_url}: {e2}")
    except urllib.error.URLError as e:
        raise ConnectionError(f"Failed to connect to local Ollama at {base_url}: {e}")
    text = result.get("message", {}).get("content", "").strip()
    return text, result.get("done_reason", "")


def _post_chat(payload, base_url, timeout):
    req = urllib.request.Request(
        f"{base_url}/api/chat",
        data=json.dumps(payload).encode("utf-8"),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        return json.loads(resp.read().decode("utf-8"))


def query_ollama(
    messages: List[Dict[str, str]],
    model: str = DEFAULT_CHAT_MODEL,
    temperature: float = 0.7,
    base_url: str = OLLAMA_BASE_URL,
    timeout: int = DEFAULT_TIMEOUT,
    keep_alive: str = DEFAULT_KEEP_ALIVE,
    num_predict: Optional[int] = None,
    num_ctx=None,
    think=None,
) -> str:
    """Synchronous call to Ollama /api/chat. Returns response text."""
    text, _ = query_ollama_full(
        messages, model, temperature, base_url, timeout, keep_alive, num_predict, num_ctx, think,
    )
    return text


def stream_ollama(
    messages: List[Dict[str, str]],
    model: str = DEFAULT_CHAT_MODEL,
    temperature: float = 0.7,
    base_url: str = OLLAMA_BASE_URL,
    timeout: int = DEFAULT_TIMEOUT,
    keep_alive: str = DEFAULT_KEEP_ALIVE,
    num_predict: Optional[int] = None,
):
    """Generator that yields streaming text tokens from Ollama /api/chat in real time."""
    options: Dict[str, Any] = {
        "temperature": temperature,
    }
    if num_predict is not None:
        options["num_predict"] = num_predict

    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
        "keep_alive": keep_alive,
        "options": options,
    }

    data = json.dumps(payload).encode("utf-8")
    req = urllib.request.Request(
        f"{base_url}/api/chat",
        data=data,
        headers={"Content-Type": "application/json"},
        method="POST",
    )

    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            for line in resp:
                if not line:
                    continue
                chunk = json.loads(line.decode("utf-8"))
                content = chunk.get("message", {}).get("content", "")
                if content:
                    yield content
                if chunk.get("done", False):
                    break
    except urllib.error.URLError as e:
        raise ConnectionError(f"Failed to connect to local Ollama at {base_url}: {e}")


def query_rafiq(
    system_prompt: str,
    user_prompt: str,
    conversation_history: Optional[List[Dict[str, str]]] = None,
    task_type: str = "chat",  # 'chat' | 'code' | 'health'
    model_override: Optional[str] = None,
    temperature: float = 0.7,
    num_predict: Optional[int] = None,
    num_ctx=None,
    think=None,
    with_meta=False,
):
    """Dispatches query to appropriate local model based on task type."""
    if model_override:
        model = model_override
    elif task_type == "code":
        model = DEFAULT_CODE_MODEL
    else:
        model = DEFAULT_CHAT_MODEL

    if num_predict is None:
        num_predict = DEFAULT_CODE_MAX_TOKENS if task_type == "code" else DEFAULT_CHAT_MAX_TOKENS

    messages = [{"role": "system", "content": system_prompt}]

    if conversation_history:
        messages.extend(conversation_history)

    messages.append({"role": "user", "content": user_prompt})

    text, done_reason = query_ollama_full(
        messages=messages,
        model=model,
        temperature=temperature,
        num_predict=num_predict,
        num_ctx=num_ctx,
        think=think,
    )
    return (text, done_reason) if with_meta else text


def stream_rafiq(
    system_prompt: str,
    user_prompt: str,
    conversation_history: Optional[List[Dict[str, str]]] = None,
    task_type: str = "chat",
    model_override: Optional[str] = None,
    temperature: float = 0.7,
    num_predict: Optional[int] = None,
):
    """Yields streaming tokens for Rafiq in real-time."""
    if model_override:
        model = model_override
    elif task_type == "code":
        model = DEFAULT_CODE_MODEL
    else:
        model = DEFAULT_CHAT_MODEL

    if num_predict is None:
        num_predict = DEFAULT_CODE_MAX_TOKENS if task_type == "code" else DEFAULT_CHAT_MAX_TOKENS

    messages = [{"role": "system", "content": system_prompt}]
    if conversation_history:
        messages.extend(conversation_history)
    messages.append({"role": "user", "content": user_prompt})

    yield from stream_ollama(
        messages=messages,
        model=model,
        temperature=temperature,
        num_predict=num_predict,
    )
