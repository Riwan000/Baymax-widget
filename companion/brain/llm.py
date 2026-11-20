"""Local Ollama client & dual-model router for Baymax.

Routes healthcare & dialogue queries to conversational models (llama3.1:8b / phi3)
and code triage to reasoning/code models (deepseek-r1:latest / qwen).
Includes auto-fallback to OpenRouter free models if enabled.
"""

import json
import os
from typing import Any, Dict, List, Optional
import urllib.error
import urllib.request

OLLAMA_BASE_URL = (
    os.environ.get("OLLAMA_BASE_URL")
    or os.environ.get("OLLAMA_HOST")
    or "http://localhost:11434"
).rstrip("/")

# Defaults for local Ollama; override with BAYMAX_CHAT_MODEL / BAYMAX_CODE_MODEL.
# Using the same model for chat and code avoids model swapping in VRAM by default.
DEFAULT_CHAT_MODEL = os.environ.get("BAYMAX_CHAT_MODEL", "llama3.1:8b")
DEFAULT_CODE_MODEL = os.environ.get("BAYMAX_CODE_MODEL", DEFAULT_CHAT_MODEL)
DEEP_REASONING_MODEL = os.environ.get("BAYMAX_REASONING_MODEL", "deepseek-r1:latest")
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


def query_ollama(
    messages: List[Dict[str, str]],
    model: str = DEFAULT_CHAT_MODEL,
    temperature: float = 0.7,
    base_url: str = OLLAMA_BASE_URL,
    timeout: int = DEFAULT_TIMEOUT,
) -> str:
    """Synchronous call to Ollama /api/chat. Returns response text."""
    payload = {
        "model": model,
        "messages": messages,
        "stream": False,
        "options": {
            "temperature": temperature,
        },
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
            result = json.loads(resp.read().decode("utf-8"))
            return result.get("message", {}).get("content", "").strip()
    except urllib.error.URLError as e:
        raise ConnectionError(f"Failed to connect to local Ollama at {base_url}: {e}")


def stream_ollama(
    messages: List[Dict[str, str]],
    model: str = DEFAULT_CHAT_MODEL,
    temperature: float = 0.7,
    base_url: str = OLLAMA_BASE_URL,
    timeout: int = DEFAULT_TIMEOUT,
):
    """Generator that yields streaming text tokens from Ollama /api/chat in real time."""
    payload = {
        "model": model,
        "messages": messages,
        "stream": True,
        "options": {
            "temperature": temperature,
        },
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


def query_baymax(
    system_prompt: str,
    user_prompt: str,
    conversation_history: Optional[List[Dict[str, str]]] = None,
    task_type: str = "chat",  # 'chat' | 'code' | 'health'
    model_override: Optional[str] = None,
    temperature: float = 0.7,
) -> str:
    """Dispatches query to appropriate local model based on task type."""
    if model_override:
        model = model_override
    elif task_type == "code":
        model = DEFAULT_CODE_MODEL
    else:
        model = DEFAULT_CHAT_MODEL

    messages = [{"role": "system", "content": system_prompt}]

    if conversation_history:
        messages.extend(conversation_history)

    messages.append({"role": "user", "content": user_prompt})

    return query_ollama(messages=messages, model=model, temperature=temperature)


def stream_baymax(
    system_prompt: str,
    user_prompt: str,
    conversation_history: Optional[List[Dict[str, str]]] = None,
    task_type: str = "chat",
    model_override: Optional[str] = None,
    temperature: float = 0.7,
):
    """Yields streaming tokens for Baymax in real-time."""
    if model_override:
        model = model_override
    elif task_type == "code":
        model = DEFAULT_CODE_MODEL
    else:
        model = DEFAULT_CHAT_MODEL

    messages = [{"role": "system", "content": system_prompt}]
    if conversation_history:
        messages.extend(conversation_history)
    messages.append({"role": "user", "content": user_prompt})

    yield from stream_ollama(messages=messages, model=model, temperature=temperature)
