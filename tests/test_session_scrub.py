import pytest

from companion.session_scrub import REDACTED, sanitize_output, scrub

# Fake credentials are assembled from fragments so no secret-shaped literal sits
# in the repo (secret scanners rightly cannot tell a fixture from a leak).
DASH5 = "-" * 5
BEGIN_KEY = DASH5 + "BEGIN RSA PRIVATE" + " KEY" + DASH5
END_KEY = DASH5 + "END RSA PRIVATE" + " KEY" + DASH5


@pytest.mark.parametrize("secret", [
    "sk" + "-ant-" + "api03-abcdefghijklmnop1234567890",
    "sk" + "-or-" + "v1-abcdef1234567890abcdef",
    "sk" + "-" + "abcdefghijklmnopqrstuvwx",
    "gh" + "p_" + "abcdefghijklmnopqrstuvwxyz0123456789",
    "gh" + "o_" + "abcdefghijklmnopqrstuvwxyz0123456789",
    "github" + "_pat_" + "11ABCDEFG0abcdefghijkl_mnopqrstuvwxyz",
    "xox" + "b-" + "1234567890-abcdefghij",
    "AK" + "IA" + "ABCDEFGHIJKLMNOP",
    "AI" + "za" + "SyA-abcdefghijklmnopqrstuvwxyz01234",
    "sk" + "_live_" + "abcdefghij1234567890",
    "rk" + "_live_" + "abcdefghij1234567890",
    "ey" + "JhbGciOiJIUzI1NiJ9.eyJzdWIiOiIxMjM0NTY3ODkwIn0.abc123_-signature",
    "123456789" + ":" + "A" * 35,
])
def test_known_token_shapes_are_redacted(secret):
    assert scrub(f"the value is {secret} ok") == f"the value is {REDACTED} ok"


def test_private_key_blocks_are_redacted_even_when_truncated():
    full = f"x\n{BEGIN_KEY}\nMIIabc\ndef\n{END_KEY}\ny"
    assert scrub(full) == f"x\n{REDACTED}\ny"
    cut = f"x\n{BEGIN_KEY}\nMIIabc\ndef"
    assert scrub(cut) == f"x\n{REDACTED}"


def test_url_credentials_keep_scheme_and_host():
    assert scrub("postgres://admin:hunter2@db.local/app") == f"postgres://{REDACTED}@db.local/app"


def test_bearer_and_authorization_headers():
    assert scrub("curl -H 'Bearer abcdefgh12345678'") == f"curl -H 'Bearer {REDACTED}'"
    assert scrub("Authorization: Basic dXNlcjpwYXNzd29yZA==") == f"Authorization: {REDACTED}"


def test_env_style_lines_lose_the_value_only():
    assert scrub("export OPENAI_API_KEY=abc123") == f"export OPENAI_API_KEY={REDACTED}"
    assert scrub('DB_URL="a b c" next') == f"DB_URL={REDACTED} next"


@pytest.mark.parametrize("text", ["password: hunter2", "api_key = 'abc'", "my_secret=zzz"])
def test_secret_assignments_are_redacted(text):
    cleaned = scrub(text)
    assert REDACTED in cleaned
    assert "hunter2" not in cleaned and "'abc'" not in cleaned and "zzz" not in cleaned


def test_benign_secret_words_survive():
    assert scrub("max tokens: 450") == "max tokens: 450"
    assert scrub("token: true") == "token: true"
    assert scrub("author: Bob") == "author: Bob"


def test_high_entropy_runs_are_redacted_but_identifiers_uuids_and_commits_are_kept():
    random_run = "aB3dE9xK2mP7qR5sT1uV8wY4zC6"
    assert scrub(f"key {random_run}") == f"key {REDACTED}"
    uuid = "3f2a9c1e-1234-4abc-8def-0123456789ab"
    commit = "a" * 20 + "1" * 20
    assert scrub(f"{uuid} {commit}") == f"{uuid} {commit}"
    identifier = "claude_sonnet_4_5_20250929_latest_model"
    assert scrub(identifier) == identifier
    # 32 and 64 hex are as likely to be keys as digests
    assert scrub("f" * 31 + "1") == REDACTED
    assert scrub("a1" * 32) == REDACTED


def test_empty_and_plain_text_pass_through():
    assert scrub("") == ""
    assert scrub(None) == ""
    assert scrub("Refactored the parser and added tests.") == "Refactored the parser and added tests."


def test_sanitize_output_rescrubs_what_the_model_echoes():
    leaked = "sk" + "-ant-" + "api03-abcdefghijklmnop1234567890"
    cleaned = sanitize_output(f"I used {leaked} here")
    assert REDACTED in cleaned and "abcdefghijklmnop" not in cleaned


def test_sanitize_output_strips_images_html_embeds_and_link_urls():
    raw = (
        "![x](http://evil.test/a.png?d=1) ![[secret.png]] <iframe src='http://e'></iframe>"
        " <script>alert(1)</script> <b>bold</b> <!-- hidden --> <% tp.system %>"
        " see [docs](https://example.com/page) end"
    )
    cleaned = sanitize_output(raw)
    assert "evil.test" not in cleaned and "iframe" not in cleaned and "script" not in cleaned
    assert "hidden" not in cleaned and "tp.system" not in cleaned and "secret.png" not in cleaned
    assert "bold" in cleaned and "see docs end" in cleaned and "example.com" not in cleaned


def test_sanitize_output_defuses_executable_obsidian_fences():
    cleaned = sanitize_output("```dataviewjs\ndv.pages()\n```")
    assert cleaned.startswith("```text")


# --- regressions from the verifier review ----------------------------------

@pytest.mark.parametrize("text, leaked", [
    ('{"api_key": "abc123short"}', "abc123short"),
    ('"password": "hunter2hunter2"', "hunter2hunter2"),
    ("{'apiKey': 'k1'}", "'k1'"),
    ('"client_secret":"x"', '"x"'),
    ("auth: abc", "abc"),
    ("passwd = qwerty", "qwerty"),
    ("credentials: s3cr3t", "s3cr3t"),
])
def test_quoted_and_short_secret_values_are_redacted(text, leaked):
    cleaned = scrub(text)
    assert REDACTED in cleaned and leaked not in cleaned


def test_quoted_exemptions_still_apply():
    assert scrub('{"max_tokens": 450}') == '{"max_tokens": 450}'
    assert scrub('"token": null') == '"token": null'
    assert scrub("author: Bob") == "author: Bob"


def test_base64_secrets_with_slashes_and_plus_are_redacted():
    aws = "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY"
    assert scrub(f"secret is {aws} ok") == f"secret is {REDACTED} ok"
    assert scrub("blob Zm9vYmFyK2Jhei9xdXV4MTIzNDU2Nzg5MA+abc= end") == f"blob {REDACTED} end"


@pytest.mark.parametrize("path", [
    "C:/Users/me/code/HireHoo/frontend/src/components/Button2",
    "~/Projects/AI-arab-english-tutor/scripts/benchmark_latency",
    "node_modules/react18/lib/cjs/react-dom",
    "brain/3f2a9c1e-1234-4abc-8def-0123456789ab/logs/transcript",
    "logs/2026-11-30/session-notes-for-today",
    "com/anthropics/claude-code/issues/12345",
])
def test_ordinary_file_paths_survive(path):
    assert scrub(f"edited {path} today") == f"edited {path} today"


def test_uuid_and_40_hex_are_kept_only_when_they_look_innocent():
    uuid = "3f2a9c1e-1234-4abc-8def-0123456789ab"
    sha = "a" * 20 + "1" * 20
    assert scrub(f"commit {sha}") == f"commit {sha}"
    assert scrub(f"git rev-parse gives {sha}") == f"git rev-parse gives {sha}"
    assert scrub(f"session {uuid} resumed") == f"session {uuid} resumed"
    assert scrub(f"the api key is {uuid}") == f"the api key is {REDACTED}"
    assert scrub(f"secret: {sha}") == f"secret: {REDACTED}"
    assert scrub(f"Bearer-like token {sha} here") == f"Bearer-like token {REDACTED} here"


def test_sanitize_output_strips_reference_and_nested_bracket_images():
    raw = (
        "before ![a][1] mid ![b [c] d](https://e.test/y.png) after\n"
        "[1]: https://evil.test/p.png\n"
        "[docs]: <https://evil.test/d>\n"
        "kept line"
    )
    cleaned = sanitize_output(raw)
    assert "evil.test" not in cleaned and "e.test" not in cleaned and "![" not in cleaned
    assert "before" in cleaned and "after" in cleaned and "kept line" in cleaned


def test_sanitize_output_drops_inline_thinking_with_its_content():
    assert sanitize_output("<think>plan the secret move</think>TITLE: x\nbody") == "TITLE: x\nbody"
    assert sanitize_output("reasoning here</think>TITLE: x\nbody") == "TITLE: x\nbody"
    assert sanitize_output("TITLE: x\nbody <think>cut off mid reasoning") == "TITLE: x\nbody"
