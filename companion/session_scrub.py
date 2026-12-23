"""Secret scrubbing and output sanitizing for session summaries.

Summaries are written into an Obsidian vault that is often cloud-synced, so
anything that reaches the digest or the model's answer can leave the machine.
scrub() therefore runs on the digest *before* the LLM sees it (a local model
can still echo what it was given) and again on the LLM output before anything
is written. It deliberately over-redacts: a lost word in a summary is cheap,
a leaked key is not.

Known false positives, accepted on purpose: any 24+ character run that mixes
letters and digits without looking like an identifier or a path (e.g. a path
component such as media_1794739581736_8426a805) is replaced, and so is
`tokenizer: llama`-style config unless the value is a short integer or a
true/false/null word.

UUIDs and 40-hex strings are kept only when they look like what they usually
are: a commit hash after a git word (commit, sha, rev, ...), or a path segment.
They are also kept when nothing around them mentions a key, but a UUID or hex
string that follows key/token/secret/password/auth words (Heroku keys are
UUIDs, some HMAC keys and legacy OAuth tokens are 40-hex) is redacted. 32- and
64-hex runs are always redacted.
"""

import re

REDACTED = "[REDACTED]"

# Tokens with a recognisable vendor prefix. Ordered most specific first so
# 'sk-ant-...' is consumed by its own rule rather than the generic 'sk-'.
_PREFIXED_TOKEN = re.compile(
    r"\b(?:"
    r"sk-ant-[A-Za-z0-9_\-]{8,}"
    r"|sk-or-[A-Za-z0-9_\-]{8,}"
    r"|sk-[A-Za-z0-9_\-]{16,}"
    r"|gh[pousr]_[A-Za-z0-9]{20,}"
    r"|github_pat_[A-Za-z0-9_]{20,}"
    r"|xox[abprs]-[A-Za-z0-9\-]{10,}"
    r"|AKIA[0-9A-Z]{16}"
    r"|AIza[0-9A-Za-z_\-]{30,}"
    r"|(?:sk|rk|pk)_live_[A-Za-z0-9]{10,}"
    r"|eyJ[A-Za-z0-9_\-]{5,}\.[A-Za-z0-9_\-]{5,}\.[A-Za-z0-9_\-]*"
    r"|\d{8,10}:[A-Za-z0-9_\-]{35}"
    r")(?![A-Za-z0-9])"
)
# An unterminated block (digest cut in the middle) still hides everything after
# the header, which is the safe reading of a truncated key.
_PRIVATE_KEY = re.compile(
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----(?:.*?-----END [A-Z ]*PRIVATE KEY-----|.*\Z)",
    re.DOTALL,
)
_URL_CREDENTIALS = re.compile(r"([A-Za-z][A-Za-z0-9+.\-]*://)[^\s/:@]+:[^\s/@]+@")
_BEARER = re.compile(r"\b(Bearer\s+)[A-Za-z0-9._~+/=\-]{8,}", re.IGNORECASE)
# A whole header line: "Authorization: Basic <b64>" has a scheme word before the
# secret, so the generic one-token assignment rule would leave the secret behind.
_AUTH_HEADER = re.compile(r"(?i)\b(authorization\s*[:=]\s*)[^\n]+")
_ENV_LINE = re.compile(r"\b([A-Z][A-Z0-9_]{2,})=(?:\"[^\"\n]*\"|'[^'\n]*'|\S+)")

# name[quote] (:|=) value. The optional quote after the name is what makes the
# JSON/YAML form  "api_key": "abc"  match; without it the closing quote sits
# between the name and the colon and the whole line slips through. 'auth' only
# counts as a whole word so 'author: Bob' survives.
_SECRET_NAME = (
    r"[A-Za-z0-9_.\-]*"
    r"(?:api[_\-]?key|secret|token|passw(?:or)?d|pwd|credential"
    r"|(?<![A-Za-z])auth(?![A-Za-z])|auth[_\-]?(?:key|token))"
    r"(?:s|[_.\-][A-Za-z0-9_.\-]*)?"
)
_SECRET_ASSIGNMENT = re.compile(
    r"(?i)\b(" + _SECRET_NAME + r")([\"']?)(\s*[:=]\s*)(\[REDACTED\]|\"[^\"\n]*\"|'[^'\n]*'|[^\s,;}\]]+)"
)
_BENIGN_VALUES = frozenset({
    "true", "false", "none", "null", "nil", "required", "missing", "set", "unset", "string", "str", "int",
})
_SHORT_INTEGER = re.compile(r"\d{1,5}")

# '/' and '+' are inside the run so a base64 secret is one piece (an AWS secret
# key splits into 13/7/18-char chunks otherwise); '=' only as trailing padding.
_LONG_RUN = re.compile(r"[A-Za-z0-9+/_\-]{24,}={0,2}")
_UUID = re.compile(r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}")
_GIT_SHA = re.compile(r"[0-9a-f]{40}")
# word / Word / WORD / number chunks: what identifiers and slugs are made of.
_IDENTIFIER_CHUNK = re.compile(r"[A-Za-z][a-z]+|[A-Z]+|\d{1,8}")
# One '-'/'_' separated piece of a path segment: react18, Users, HireHoo,
# camelCase, API, 2026. Random base64 pieces (K7MDENG, wJalrXUtnFEMI) match none.
_PATH_PART = re.compile(
    r"[a-z]+\d{0,3}|\d{1,8}|[A-Z][a-z]+\d{0,3}(?:[A-Z][a-z]+\d{0,3})*"
    r"|[a-z]+(?:[A-Z][a-z]+\d{0,3})+|[A-Z]{1,6}\d{0,3}"
)
_GIT_CONTEXT = re.compile(
    r"(?i)(?:commit|sha\d*|hash|rev|revision|merge|cherry-pick|checkout|tag|head|reset|revert)\W{0,8}$"
)
_SECRET_CONTEXT = re.compile(
    r"(?i)(?:key|token|secret|passw\w*|pwd|credential\w*|auth\w*|bearer|api)\W{0,12}(?:\w+\W{1,3}){0,2}$"
)
_CONTEXT_WINDOW = 48


def _looks_like_identifier(run):
    chunks = [c for c in re.split(r"[_\-]", run) if c]
    return len(chunks) > 1 and all(_IDENTIFIER_CHUNK.fullmatch(c) for c in chunks)


def _is_path_segment(segment):
    if _UUID.fullmatch(segment) or _GIT_SHA.fullmatch(segment):
        return True
    parts = [p for p in re.split(r"[_\-]", segment) if p]
    return bool(parts) and all(_PATH_PART.fullmatch(p) for p in parts)


def _redact_long_run(match):
    """Replaces opaque 24+ character runs; keeps identifiers, file paths and
    context-appropriate UUIDs/commit hashes (see the module docstring)."""
    run = match.group(0)
    if not (re.search(r"[A-Za-z]", run) and re.search(r"\d", run)):
        return run

    if "/" in run or "+" in run:
        segments = [s for s in run.split("/") if s]
        if "+" not in run and len(segments) > 1 and all(_is_path_segment(s) for s in segments):
            return run
        return REDACTED

    before = match.string[max(0, match.start() - _CONTEXT_WINDOW):match.start()]
    if _UUID.fullmatch(run) or _GIT_SHA.fullmatch(run):
        if _GIT_CONTEXT.search(before):
            return run
        return REDACTED if _SECRET_CONTEXT.search(before) else run
    if _looks_like_identifier(run):
        return run
    return REDACTED


def _redact_assignment(match):
    name, quote, sep, value = match.group(1), match.group(2), match.group(3), match.group(4)
    bare = value.strip("\"'").strip()
    if bare.lower() in _BENIGN_VALUES or _SHORT_INTEGER.fullmatch(bare):
        return match.group(0)
    return f"{name}{quote}{sep}{REDACTED}"


def scrub(text):
    """Returns text with credential-shaped content replaced by [REDACTED]."""
    if not text:
        return ""
    text = _PRIVATE_KEY.sub(REDACTED, text)
    text = _URL_CREDENTIALS.sub(lambda m: f"{m.group(1)}{REDACTED}@", text)
    text = _PREFIXED_TOKEN.sub(REDACTED, text)
    text = _BEARER.sub(lambda m: f"{m.group(1)}{REDACTED}", text)
    text = _AUTH_HEADER.sub(lambda m: f"{m.group(1)}{REDACTED}", text)
    text = _ENV_LINE.sub(lambda m: f"{m.group(1)}={REDACTED}", text)
    text = _SECRET_ASSIGNMENT.sub(_redact_assignment, text)
    return _LONG_RUN.sub(_redact_long_run, text)


# =============================================================================
# Obsidian-safe output
# =============================================================================

_THINK_BLOCK = re.compile(r"<think\b[^>]*>.*?</think\s*>", re.IGNORECASE | re.DOTALL)
_THINK_CLOSE = re.compile(r"</think\s*>", re.IGNORECASE)
_THINK_OPEN_TO_END = re.compile(r"<think\b[^>]*>.*\Z", re.IGNORECASE | re.DOTALL)
_ACTIVE_HTML = re.compile(
    r"<(iframe|script|style|object|embed)\b.*?</\1\s*>|<(?:iframe|script|style|object|embed)\b[^>]*>",
    re.IGNORECASE | re.DOTALL,
)
_HTML_COMMENT = re.compile(r"<!--.*?-->", re.DOTALL)
_HTML_TAG = re.compile(r"</?[A-Za-z][^>]*>")
_TEMPLATER_TAG = re.compile(r"<%.*?%>", re.DOTALL)
# Alt text may itself contain one level of brackets: ![b [c] d](url)
_ALT = r"(?:[^\[\]]|\[[^\]]*\])*"
_MD_IMAGE = re.compile(r"!\[" + _ALT + r"\]\([^)\n]*\)")
# Reference style: ![alt][id] with a separate  [id]: https://...  definition.
_MD_IMAGE_REF = re.compile(r"!\[" + _ALT + r"\]\s*\[[^\]\n]*\]")
_MD_REF_DEFINITION = re.compile(
    r"^[ \t]*\[[^\]\n]+\]:[ \t]*<?(?:https?|ftp|file)://\S*>?.*$", re.IGNORECASE | re.MULTILINE
)
_WIKI_EMBED = re.compile(r"!\[\[[^\]]*\]\]")
_MD_LINK = re.compile(r"\[([^\]]+)\]\((?:https?|ftp|file)://[^)]*\)", re.IGNORECASE)
# Obsidian runs these fenced blocks as code when the Dataview / JS Engine
# plugins are installed, so a model that "writes" one would execute on open.
_EXECUTABLE_FENCE = re.compile(r"^(\s*(?:```|~~~))\s*(dataviewjs|dataview|js-engine|templater)\b", re.IGNORECASE | re.MULTILINE)


def strip_thinking(text):
    """Drops a model's inline reasoning, content included.

    Ollama normally returns thinking in its own field, but a model or template
    that inlines <think>...</think> would otherwise leak its scratch work into
    a synced note. A closing tag with no opener means the reasoning started
    before our text did; an opener with no closer means the answer was cut off
    inside its reasoning, so nothing after it is usable."""
    text = _THINK_BLOCK.sub("", text)
    closers = list(_THINK_CLOSE.finditer(text))
    if closers:
        text = text[closers[-1].end():]
    return _THINK_OPEN_TO_END.sub("", text)


def sanitize_output(text):
    """Scrubs an LLM answer and strips content Obsidian would fetch or execute.

    Images and iframes make the app request a remote URL when the note opens
    (a way to exfiltrate whatever the model was tricked into echoing); link
    text is kept but the URL is dropped for the same reason.
    """
    text = scrub(strip_thinking(text or ""))
    text = _TEMPLATER_TAG.sub("", text)
    text = _ACTIVE_HTML.sub("", text)
    text = _HTML_COMMENT.sub("", text)
    text = _HTML_TAG.sub("", text)
    text = _WIKI_EMBED.sub("", text)
    text = _MD_IMAGE.sub("", text)
    text = _MD_IMAGE_REF.sub("", text)
    text = _MD_REF_DEFINITION.sub("", text)
    text = _MD_LINK.sub(r"\1", text)
    text = _EXECUTABLE_FENCE.sub(r"\1text", text)
    return text.strip()
