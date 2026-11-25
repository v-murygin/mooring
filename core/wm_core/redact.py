"""Token- and password-like text replaced with MARK before session text is stored or sent.

Only known shapes are matched: private key blocks, key prefixes (GitHub, GitLab, Anthropic,
OpenAI, Stripe, Slack, AWS, Telegram, Google), Bearer and Basic credentials, JWTs, the password
of a URL, the value of a `--token value` flag, and the value of a key=value, key: value or
"key": "value" pair whose key names a secret. There is no rule for long random-looking text: it
would hide paths, SHAs and ids. Pure: no I/O, and a match is never logged. Running `text` twice
gives the same result as running it once.

Every rule runs in linear time: a rule starts only where its run of characters starts (a
lookbehind, not `\b`, which would restart inside "a.a.a..." or "sk-sk-..."), and the parts that
could rescan a long run are bounded or possessive. A report can be large, and Python's `re`
holds the GIL while it runs.
"""

import re

MARK = "[secret hidden]"

_I = re.IGNORECASE
_SECRET_KEY = (
    r"(?:password|passwd|secret|token|api[_-]?key|access[_-]?key|secret[_-]?key|"
    r"private[_-]?key|auth|authorization|credentials?)"
)
_KEY_NAMES_A_SECRET = re.compile(rf"{_SECRET_KEY}\Z", _I)

# A value already hidden, or the scheme word of a credential that follows it.
_NOT_DONE = r"(?!\[secret hidden\]|(?:Bearer|Basic)\s)"
# A key whose last word names a secret, starting where its run of name characters starts.
_KEY = rf"""(?<![\w.-])[\w.-]*?{_SECRET_KEY}["']?"""
# The characters a `key: value` value can hold; brackets and parentheses end it.
_PROSE_VALUE = r"""[^\s,;"'`&()\[\]{}<>]"""

# (pattern, replacement), applied in order.
_RULES: list[tuple[re.Pattern[str], str]] = [
    # PEM private key blocks; an unterminated block hides the rest of the text.
    (re.compile(
        r"-----BEGIN [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----"
        r"(?:.*?-----END [A-Z0-9 ]*PRIVATE KEY(?: BLOCK)?-----|.*\Z)",
        re.DOTALL,
    ), MARK),
    # Key prefixes.
    (re.compile(r"(?<![\w-])(?:gh[pousr]_[A-Za-z0-9]{20,}|github_pat_[A-Za-z0-9_]{20,})"), MARK),
    (re.compile(r"(?<![\w-])glpat-[A-Za-z0-9_-]{20,}"), MARK),
    (re.compile(r"(?<![\w-])sk-(?=[A-Za-z_-]*+\d)[A-Za-z0-9_-]{20,}"), MARK),
    (re.compile(r"(?<![\w-])(?:sk|rk)_(?:live|test)_[A-Za-z0-9]{16,}"), MARK),
    (re.compile(r"(?<![\w-])xox[abprs]-[A-Za-z0-9-]{10,}"), MARK),
    (re.compile(
        r"(?<![\w.+-])https?://hooks\.slack\.com/(?:services|workflows|triggers)/[A-Za-z0-9/_-]+"),
     MARK),
    (re.compile(r"(?<![\w-])(?:AKIA|ASIA)[A-Z0-9]{16}(?![\w-])"), MARK),
    (re.compile(r"(?:(?<=bot)|(?<![\w:]))\d{8,10}:[A-Za-z0-9_-]{30,}+(?![\w-])"), MARK),
    (re.compile(r"(?<![\w-])AIza[A-Za-z0-9_-]{30,}"), MARK),
    # JWTs: three base64url segments, the first a JSON header.
    (re.compile(r"(?<![\w-])eyJ[A-Za-z0-9_-]{8,}+\.[A-Za-z0-9_-]{8,}+\.[A-Za-z0-9_-]*+"), MARK),
    # Bearer and Basic credentials, the scheme as HTTP writes it: a Bearer value is a long run
    # with a digit; a Basic value is base64 with a digit or padding.
    (re.compile(r"(?<![\w-])Bearer[ \t]+(?=[\w.~+/=-]*?\d)[\w.~+/=-]{16,}+"),
     f"Bearer {MARK}"),
    (re.compile(r"(?<![\w-])Basic[ \t]+(?=[A-Za-z+/]*+[0-9=])[A-Za-z0-9+/]{16,}+={0,2}"
                r"(?![\w.~+/=-])"),
     f"Basic {MARK}"),
    # An Authorization header with its scheme: whatever the value.
    (re.compile(
        rf"((?<![\w-])Authorization[ \t]*:[ \t]*(?:Bearer|Basic|Token|Digest)[ \t]+){_NOT_DONE}"
        r"""[^\s"'`]+""",
        _I,
    ), rf"\1{MARK}"),
    # The password of scheme://user:password@host: up to the last @ before the first `/`, else
    # (a password with a `/`) up to the last @ that a host follows. The parts are bounded, so a
    # run of "a://u:" costs a fixed amount per start.
    (re.compile(
        r"(?<![a-z0-9+.-])([a-z][a-z0-9+.-]{0,31}://[^\s:/@]{1,256}:)"
        r"(?:[^\s/]{1,256}|\S{1,256})@(?=[^\s/@?#]{1,256}(?:[/?#\s]|\Z))",
        _I,
    ), rf"\1{MARK}@"),
    # "key": "value" and key = 'value' whose key names a secret; an escaped quote stays inside.
    (re.compile(
        rf"""({_KEY}[ \t]*[:=][ \t]*(["'])(?:(?:Bearer|Basic)[ \t]+)?){_NOT_DONE}"""
        r"""(?:\\.|(?!\2)[^\\\n])++\2""",
        _I,
    ), rf"\1{MARK}\2"),
    # --token value and --password value.
    (re.compile(
        rf"""((?<![\w.-])--[\w-]*?{_SECRET_KEY}[ \t]+){_NOT_DONE}[^\s"'`\-][^\s"'`]*+""", _I,
    ), rf"\1{MARK}"),
    # key=value whose key names a secret: any value, up to whitespace or `&`; trailing
    # punctuation stays outside.
    (re.compile(
        rf"""({_KEY}[ \t]*=[ \t]*(?:(?:Bearer|Basic)[ \t]+)?){_NOT_DONE}"""
        r"""[^\s"'`=&](?:[^\s&]*[^\s&,;.:)\]}>"'`])?""",
        _I,
    ), rf"\1{MARK}"),
    # key: value whose key names a secret, only when the value looks like a credential: six or
    # more characters with a letter and a digit or one of $!@#%^*+=~, so "auth: AuthConfig",
    # "password: str", "token: 1200" and "token: access_token" stay.
    (re.compile(
        rf"""({_KEY}[ \t]*:[ \t]*(?:(?:Bearer|Basic)[ \t]+)?){_NOT_DONE}"""
        rf"""(?={_PROSE_VALUE}*?[A-Za-z])"""
        rf"""(?={_PROSE_VALUE}*?[0-9$!@#%^*+=~]){_PROSE_VALUE}{{6,}}+""",
        _I,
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


def names_a_secret(key: str) -> bool:
    """Whether a name ends with a word that names a secret: `GITHUB_TOKEN`, `db password`."""
    return bool(_KEY_NAMES_A_SECRET.search(key))
