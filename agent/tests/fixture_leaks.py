"""The leak check shared by the fixture tests: patterns of its own, kept apart from the redactor's
rules so a gap in one shows."""
import json
import os
import pwd
import re
import socket

from wm_agent import devrecord


def home_and_login() -> tuple[str, str]:
    entry = pwd.getpwuid(os.getuid())
    return entry.pw_dir, entry.pw_name


LEAKS = (
    r"[A-Za-z0-9._%+-]+@[A-Za-z0-9-]+(?:\.[A-Za-z0-9-]+)*\.[A-Za-z]{2,}",
    r"/(?:Users|home|private/var/folders)/(?!user\b)[^/\s\"\\]+",
    r"(?i)\b(?:bearer|basic|token)\s+[A-Za-z0-9+/=._~-]{6,}",
    r"(?i)authorization\\?\"?\s*[:=]\s*\\?\"?(?!\[REDACTED\])[^\s\"\\]",
    r"\b(?:sk|pk|rk)-[A-Za-z0-9_-]{12,}",
    r"\b(?:ghp|gho|ghu|ghs|ghr|github_pat)_[A-Za-z0-9_]{12,}",
    r"\bxox[a-z]-[A-Za-z0-9-]{8,}",
    r"\bAKIA[0-9A-Z]{12,}",
    r"\bAIza[0-9A-Za-z_-]{20,}",
    r"\beyJ[A-Za-z0-9_-]{4,}\.[A-Za-z0-9_-]{4,}\.",
    r"-----BEGIN [A-Z ]*PRIVATE KEY-----",
)
# A key that names a credential holds `[REDACTED]`, a number or a flag; nothing else.
CREDENTIAL_KEY = re.compile(r"(?i)token|secret|passw|cookie|credential|api_?key|authorization")


def _credential_values(value, found: list[str]) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if CREDENTIAL_KEY.search(key) and not isinstance(item, (int, float, bool, dict)) \
                    and item is not None and item != "[REDACTED]":
                found.append(f"{key}: {str(item)[:40]}")
            _credential_values(item, found)
    elif isinstance(value, list):
        for item in value:
            _credential_values(item, found)


def unredacted(text: str, markers: list[str] = ()) -> list[str]:
    home, login = home_and_login()
    found = [m.group(0) for p in LEAKS for m in re.finditer(p, text)]
    found += [home] if home in text else []
    host = socket.gethostname().removesuffix(".local")
    found += re.findall(rf"(?i)\b{re.escape(host)}\b", text) if len(host) >= 3 else []
    found += re.findall(rf"(?i)\b{re.escape(login)}\b", text) if len(login) >= 3 else []
    wanted = set(markers)
    found += [w for w in set(re.findall(r"[A-Za-z][A-Za-z0-9._-]{2,}", text))
              if devrecord.marker(w) in wanted]
    for line in text.splitlines():
        try:
            body = json.loads(line)
        except ValueError:
            continue
        inner = body.get("line") if isinstance(body, dict) else None
        if isinstance(inner, str):
            try:
                _credential_values(json.loads(inner), found)
            except ValueError:
                pass
        _credential_values(body, found)
    return found
