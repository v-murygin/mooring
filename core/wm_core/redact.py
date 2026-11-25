"""Token- and password-like text replaced with MARK before session text is stored or sent.

Only known shapes are matched: private key blocks, key prefixes (GitHub, Anthropic, OpenAI,
Slack, AWS, Telegram, Google), Bearer and Basic credentials, JWTs, the password of a URL, and
the value of a key=value, key: value or "key": "value" pair whose key names a secret. There is
no rule for long random-looking text: it would hide paths, SHAs and ids. Pure: no I/O, and a
match is never logged. Running `text` twice gives the same result as running it once.
"""

import re

MARK = "[secret hidden]"

_FLAGS = re.IGNORECASE
_SECRET_KEY = (
    r"(?:password|passwd|secret|token|api[_-]?key|access[_-]?key|secret[_-]?key|"
    r"private[_-]?key|auth|authorization|credentials?)"
)

# A value already hidden, or the scheme word of a credential that follows it.
_NOT_DONE = r"(?!\[secret hidden\]|(?:Bearer|Basic)\s)"

# (pattern, replacement), applied in order.
_RULES: list[tuple[re.Pattern[str], str]] = [
    # PEM private key blocks; an unterminated block hides the rest of the text.
    (re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----"
        r"(?:.*?-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|.*\Z)",
        re.DOTALL,
    ), MARK),
    # Key prefixes.
    (re.compile(r"\b(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"), MARK),
    (re.compile(r"\bsk-(?=[A-Za-z_-]*\d)[A-Za-z0-9_-]{20,}"), MARK),
    (re.compile(r"\bxox[abprs]-[A-Za-z0-9-]{10,}"), MARK),
    (re.compile(r"\bhttps?://hooks\.slack\.com/(?:services|workflows|triggers)/[A-Za-z0-9/_-]+"),
     MARK),
    (re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b"), MARK),
    (re.compile(r"(?:(?<=bot)|(?<![\w:]))\d{8,10}:[A-Za-z0-9_-]{30,}(?![\w-])"), MARK),
    (re.compile(r"\bAIza[A-Za-z0-9_-]{30,}"), MARK),
    # JWTs: three base64url segments, the first a JSON header.
    (re.compile(r"\beyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]*"), MARK),
    # Bearer and Basic credentials; a long run with a digit, so prose is kept.
    (re.compile(r"\b(Bearer|Basic)\s+(?=[\w.~+/=-]*\d)[\w.~+/=-]{16,}", _FLAGS), rf"\1 {MARK}"),
    # The password of scheme://user:password@host.
    (re.compile(r"\b([a-z][a-z0-9+.-]*://[^\s:/@]+:)[^\s/@]+@", _FLAGS), rf"\1{MARK}@"),
    # "key": "value" and key = 'value' whose key names a secret.
    (re.compile(
        rf"""(?<![\w.-])([\w.-]*?{_SECRET_KEY}["']?[ \t]*[:=][ \t]*(["'])"""
        rf"""(?:(?:Bearer|Basic)\s+)?){_NOT_DONE}(?:(?!\2)[^\n])+\2""",
        _FLAGS,
    ), rf"\1{MARK}\2"),
    # key=value and key: value whose key names a secret.
    (re.compile(
        rf"""(?<![\w.-])([\w.-]*?{_SECRET_KEY}["']?[ \t]*[:=][ \t]*(?:(?:Bearer|Basic)\s+)?)"""
        rf"""{_NOT_DONE}[^\s,;"'`&=][^\s,;"'`&]*""",
        _FLAGS,
    ), rf"\1{MARK}"),
]


def text(value):
    """`value` with every match replaced by MARK; anything not a str comes back as it is."""
    if not isinstance(value, str):
        return value
    for pattern, replacement in _RULES:
        value = pattern.sub(replacement, value)
    return value


def tree(value):
    """A JSON-like value with `text` run on every str leaf; keys and other values are kept."""
    if isinstance(value, str):
        return text(value)
    if isinstance(value, dict):
        return {k: tree(v) for k, v in value.items()}
    if isinstance(value, list):
        return [tree(v) for v in value]
    return value
