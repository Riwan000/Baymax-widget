"""Shared local configuration for Baymax Companion.

Resolves user identity, machine name, and workspace directories from
environment variables and ``companion/data/config.json``, falling back to
sensible OS / git defaults so the repository works out of the box on any
contributor's machine without personal paths or names baked into the code.
"""

import getpass
import json
import os
from pathlib import Path
import platform
import re

CONFIG_FILE = Path(__file__).resolve().parent / "data" / "config.json"


def load_raw_config(config_path=None):
    """Loads companion/data/config.json as a dict, returning {} if absent or invalid."""
    path = Path(config_path) if config_path is not None else CONFIG_FILE
    if not path.exists():
        return {}
    try:
        data = json.loads(path.read_text(encoding="utf-8"))
        return data if isinstance(data, dict) else {}
    except Exception:
        return {}


def get_user_name(profile=None, config_path=None):
    """Returns the user's display name for greetings and system prompts.

    Precedence: BAYMAX_USER_NAME env var -> config.json ``user_name`` ->
    SQLite profile ``name`` (usually populated from git config) -> OS user ->
    ``"Developer"``.
    """
    env_name = os.environ.get("BAYMAX_USER_NAME", "").strip()
    if env_name:
        return env_name

    cfg = load_raw_config(config_path)
    cfg_name = str(cfg.get("user_name") or "").strip()
    if cfg_name:
        return cfg_name

    if isinstance(profile, dict):
        prof_name = str(profile.get("name") or "").strip()
        if prof_name:
            return prof_name

    try:
        os_user = (getpass.getuser() or "").strip()
        if os_user:
            return os_user
    except Exception:
        pass

    return "Developer"


def get_first_name(profile=None, config_path=None):
    """Returns the user's first name (first token of get_user_name)."""
    full = get_user_name(profile=profile, config_path=config_path)
    parts = full.split()
    return parts[0] if parts else "Developer"


def get_machine_name(profile=None, config_path=None):
    """Returns a friendly name for the current PC.

    Precedence: BAYMAX_MACHINE_NAME env var -> config.json ``machine_name`` ->
    SQLite profile ``hostname`` -> ``platform.node()`` -> ``"your PC"``.
    """
    env_machine = os.environ.get("BAYMAX_MACHINE_NAME", "").strip()
    if env_machine:
        return env_machine

    cfg = load_raw_config(config_path)
    cfg_machine = str(cfg.get("machine_name") or "").strip()
    if cfg_machine:
        return cfg_machine

    if isinstance(profile, dict):
        prof_host = str(profile.get("hostname") or "").strip()
        if prof_host:
            return prof_host

    host = (platform.node() or "").strip()
    if host:
        return host

    return "your PC"


def _parse_workspaces_env(raw):
    """Parses BAYMAX_WORKSPACES entries separated by os.pathsep (';' on Windows).

    Each entry may be ``Label=C:\\path\\to\\dir`` or just ``C:\\path\\to\\dir``
    (in which case the folder name is used as the label).
    """
    roots = {}
    for entry in raw.split(os.pathsep):
        entry = entry.strip().strip('"').strip("'")
        if not entry:
            continue
        # Only treat '=' as label separator when it isn't part of a path without a label
        if "=" in entry:
            label, path_str = entry.split("=", 1)
            label = label.strip()
            path_str = path_str.strip().strip('"').strip("'")
        else:
            path_str = entry
            label = ""
        if not path_str:
            continue
        p = Path(path_str).expanduser()
        roots[label or p.name or str(p)] = p
    return roots


def get_workspace_roots(config_path=None):
    """Returns a ``{label: Path}`` map of workspace directories to scan.

    Precedence:
    1. ``BAYMAX_WORKSPACES`` environment variable
    2. ``workspaces`` key in ``companion/data/config.json`` (dict or list)
    3. Existing standard developer folders under the user's home directory
    """
    env_ws = os.environ.get("BAYMAX_WORKSPACES", "").strip()
    if env_ws:
        parsed = _parse_workspaces_env(env_ws)
        if parsed:
            return parsed

    cfg = load_raw_config(config_path)
    ws = cfg.get("workspaces")
    if isinstance(ws, dict):
        roots = {}
        for label, path_str in ws.items():
            if path_str:
                p = Path(str(path_str)).expanduser()
                roots[str(label).strip() or p.name] = p
        if roots:
            return roots
    elif isinstance(ws, list):
        roots = {}
        for path_str in ws:
            if path_str:
                p = Path(str(path_str)).expanduser()
                roots[p.name or str(p)] = p
        if roots:
            return roots

    # Zero-config fallback: pick whichever conventional project folders exist
    home = Path.home()
    candidates = [
        ("Projects", home / "Projects"),
        ("Desktop Projects", home / "Desktop" / "Projects"),
        ("Documents Projects", home / "Documents" / "Projects"),
        ("Code", home / "code"),
        ("Source", home / "src"),
        ("Dev", home / "dev"),
    ]
    roots = {}
    seen = set()
    for label, path in candidates:
        if path.exists() and path.is_dir():
            try:
                resolved = path.resolve()
            except OSError:
                resolved = path
            if resolved not in seen:
                seen.add(resolved)
                roots[label] = path
    return roots


def workspace_profile_key(label):
    """Converts a workspace label into its SQLite profile key (``workspace_*``)."""
    slug = re.sub(r"[^a-z0-9]+", "_", str(label).lower()).strip("_")
    return f"workspace_{slug or 'default'}"


def format_workspace_label(profile_key):
    """Turns a ``workspace_*`` profile key back into a readable section title."""
    raw = str(profile_key)
    if raw.startswith("workspace_"):
        raw = raw[len("workspace_"):]
    return raw.replace("_", " ").strip().title() or "Workspace"
