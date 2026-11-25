"""redact: each secret shape is hidden, ordinary text is byte-identical, a second pass changes
nothing. Fake tokens are built by concatenation so no fixture reads as a real key."""

import time

import pytest

from wm_core import redact
from wm_core.redact import MARK

GH = "ghp" + "_" + "A0" * 18
JWT = "eyJ" + "hbGciOiJIUzI1NiJ9" + ".eyJ" + "zdWIiOiIxMjM0NTY3ODkwIn0" + ".sig_" + "Q1w2E3r4"
PEM = (
    "-----BEGIN " + "RSA PRIVATE KEY-----\nMIIEow" + "IBAAKCAQEA0x\nabc\n"
    "-----END " + "RSA PRIVATE KEY-----"
)

HIDDEN = [
    (f"token is {GH} now", f"token is {MARK} now"),
    ("gho" + "_" + "b1" * 18, MARK),
    ("ghs" + "_" + "c2" * 18, MARK),
    ("github" + "_pat_" + "11AB" * 10, MARK),
    ("key sk-" + "ant-" + "api03-" + "x1" * 20, f"key {MARK}"),
    ("sk-" + "proj-" + "Ab3" * 10, MARK),
    ("sk-" + "Ab3" * 10, MARK),
    ("xox" + "b-" + "1234567890-abcdefABCDEF", MARK),
    ("post to https://hooks.slack.com/services/" + "T000/B000/XXXX1111",
     f"post to {MARK}"),
    ("AKIA" + "IOSFODNN7EXAMPLE", MARK),
    ("ASIA" + "IOSFODNN7EXAMPLE", MARK),
    ("123456789" + ":" + "AAH" + "x9" * 16, MARK),
    ("https://api.telegram.org/bot" + "123456789:" + "AAH" + "x9" * 16 + "/getMe",
     f"https://api.telegram.org/bot{MARK}/getMe"),
    ("AIza" + "Sy" + "A1b2C3" * 6, MARK),
    (f"jwt {JWT} end", f"jwt {MARK} end"),
    ("Authorization: Bearer " + "abc0123456789defghij", f"Authorization: Bearer {MARK}"),
    (f"Authorization: Bearer {JWT}", f"Authorization: Bearer {MARK}"),
    ("curl -H 'Authorization: Basic " + "dXNlcjpwYXNz" + "d29yZDEyMw=='",
     f"curl -H 'Authorization: Basic {MARK}'"),
    ("postgresql://postgres:" + "hunter2" + "@db:5432/app",
     f"postgresql://postgres:{MARK}@db:5432/app"),
    ("password=" + "hunter2", f"password={MARK}"),
    ("DB_PASSWORD: " + "s3cr3t!", f"DB_PASSWORD: {MARK}"),
    ('{"api_key": "' + "abc def" + '", "user": "bob"}', f'{{"api_key": "{MARK}", "user": "bob"}}'),
    ("client_secret='" + "it\"s" + "'", f"client_secret='{MARK}'"),
    ("aws_secret_access_key = " + "wJalrXUtnFEMI/K7MDENG/bPxRfiCYEXAMPLEKEY",
     f"aws_secret_access_key = {MARK}"),
    # key: value hides only a credential-like value: 6+ characters, a letter and a digit or
    # symbol; a short one ("zz9") or a word ("AuthConfig") is kept, see KEPT
    ("accessToken: " + "zz9-abc1", f"accessToken: {MARK}"),
    ("password: " + "hunter2", f"password: {MARK}"),
    ("authorization: bearer " + "abcdef0123456789", f"authorization: bearer {MARK}"),
    ("Authorization: Basic " + "dXNlcjpwYXNz", f"Authorization: Basic {MARK}"),
    ("Authorization: token " + "abc", f"Authorization: token {MARK}"),
    ("--password " + "hunter2", f"--password {MARK}"),
    ("login --token " + "x1y2z3 --verbose", f"login --token {MARK} --verbose"),
    ("password=" + "abc,def", f"password={MARK}"),
    ("token=" + "x1&user=bob", f"token={MARK}&user=bob"),
    ('{"password": "' + 'ab\\"cd' + '", "user": "bob"}',
     f'{{"password": "{MARK}", "user": "bob"}}'),
    ("postgres://u:" + "abc/def" + "@host/db", f"postgres://u:{MARK}@host/db"),
    ("postgres://u:" + "p@ss" + "@host/db", f"postgres://u:{MARK}@host/db"),
    ("https://u:" + "p" + "@host/path/@user", f"https://u:{MARK}@host/path/@user"),
    ("sk" + "_live_" + "a1B2" * 6, MARK),
    ("rk" + "_test_" + "a1B2" * 6, MARK),
    ("glpat" + "-" + "x1Y2" * 5, MARK),
    ("Basic " + "dXNlcjpwYXNzd29yZA==", f"Basic {MARK}"),
    ("WM_SECRET_KEY=" + "AAECAwQF", f"WM_SECRET_KEY={MARK}"),
    (f"before\n{PEM}\nafter", f"before\n{MARK}\nafter"),
    ("-----BEGIN " + "OPENSSH PRIVATE KEY-----\nb3Blbn", MARK),
]


@pytest.mark.parametrize(("raw", "want"), HIDDEN)
def test_each_shape_is_hidden(raw, want):
    assert redact.text(raw) == want


KEPT = [
    "da39a3ee5e6b4b0d3255bfef95601890afd80709",
    "e3b0c44298fc1c149afbf4c8996fb92427ae41e4649b934ca495991b7852b855",
    "550e8400-e29b-41d4-a716-446655440000",
    "/Users/me/Development/app/.claude/worktrees/cs-12/core/wm_core/redact.py",
    "https://github.com/example/app/pull/12?tab=files#diff-1",
    "Готово: тесты прошли, токен не нужен.",
    "token count: 1200",
    "max_tokens: 1200",
    "password reset flow works",
    "author: Jane",
    "a bearer token is sent in the header",
    "sk-learn-is-a-python-library-name",
    "token:\n\nNext section",
    "Add basic src/components/Panel2.tsx support",
    "Basic Auth support added",
    "def login(password: str, token: str)",
    "auth: AuthConfig",
    "OAuth: enabled",
    "The secret: keep it simple",
    "Fix auth: login fails",
    "Fix authorization: login fails",
    "token: 1200",
    "max token: 120000",
    "token: Optional[str]",
    "the token: access_token.",
    "Bearer abc",
    "auth::login",
    "--token-file /tmp/t",
    "github.com:443/path",
    "```python\nx = {'a': 1}\nprint(x)\n```",
    "",
]


@pytest.mark.parametrize("raw", KEPT)
def test_ordinary_text_is_byte_identical(raw):
    assert redact.text(raw) == raw


@pytest.mark.parametrize("raw", [r for r, _ in HIDDEN] + KEPT)
def test_a_second_pass_changes_nothing(raw):
    once = redact.text(raw)
    assert redact.text(once) == once


def test_non_strings_come_back_as_they_are():
    assert redact.text(None) is None
    assert redact.text(7) == 7


def test_tree_redacts_string_leaves_and_keeps_keys_and_other_values():
    value = {"name": "env.json", "content": {"GITHUB_TOKEN": GH, "n": 3, "ok": True,
                                             "list": [GH, None, 1.5]}}
    assert redact.tree(value) == {"name": "env.json", "content": {
        "GITHUB_TOKEN": MARK, "n": 3, "ok": True, "list": [MARK, None, 1.5]}}
    assert redact.tree(GH) == MARK
    assert redact.tree(None) is None


# Inputs that made an earlier set of rules restart at every word boundary: each must stay
# linear. 200 KB is more than a report summary core keeps (64 KB).
ADVERSARIAL = ["a.", "a-", "sk-", "eyJ.", "x=", "a://", "a://u:", "@a", "token", "password=",
               "tokentoken ", "token: ", "token:'", "-----BEGIN ", "Bearer ", "Basic ",
               "1234567890:", "ghp_", "--token ", '"password": "', "a:a@", "eyJaaaaaaaa.",
               "x://u:p@", "Authorization: Bearer ", "password: a1"]


@pytest.mark.parametrize("unit", ADVERSARIAL)
def test_large_adversarial_text_is_linear(unit):
    value = unit * (200_000 // len(unit))
    start = time.perf_counter()
    redact.text(value)
    assert time.perf_counter() - start < 1.0


def test_names_a_secret():
    assert all(redact.names_a_secret(k) for k in ("GITHUB_TOKEN", "db password", "apiKey"))
    assert not any(redact.names_a_secret(k) for k in ("max_tokens", "author", "branch"))
