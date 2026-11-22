import re
from pathlib import Path

FORBIDDEN = (
    re.compile("paws" + "doc", re.IGNORECASE),
    re.compile(r"\bp" + r"d[-_]", re.IGNORECASE),
)
SKIP_DIRS = {".git", ".worktrees", ".venv", "node_modules", "dist",
             "__pycache__", ".pytest_cache", ".ruff_cache", "DerivedData", ".build"}
# The Mac app's build scratch, at the top of mac/ only.
MAC_BUILD = ("mac", "build")
ROOT = Path(__file__).resolve().parents[1]


def scan(root: Path, patterns, skip) -> list[str]:
    """Every `relpath:line` under root matching one of patterns; walks the filesystem,
    skips directories named in SKIP_DIRS, any `skip(rel)` path and files that are not
    UTF-8 text."""
    hits: list[str] = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if (any(part in SKIP_DIRS for part in rel.parts) or skip(rel)
                or not path.is_file()):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            if any(pattern.search(line) for pattern in patterns):
                hits.append(f"{rel}:{number}")
    return hits


def offending_lines(root: Path) -> list[str]:
    """Every `relpath:line` under root matching a forbidden pattern, tracked or not;
    skips `mac/build` too."""
    return scan(root, FORBIDDEN, lambda rel: rel.parts[:2] == MAC_BUILD)


def test_no_forbidden_name_anywhere():
    hits = offending_lines(ROOT)
    assert hits == [], "\n".join(hits)


def test_the_boundary_test_catches_both_patterns(tmp_path):
    (tmp_path / "a.txt").write_text("x " + "PAWS" + "Doc" + " y\n")
    (tmp_path / "b.py").write_text("name = '" + "p" + "d-core'\n")
    (tmp_path / "c.md").write_text("fine\n")
    for built in ("mac/build/x.log", "mac/WMKit/.build/y.log", "DerivedData/z.log"):
        (tmp_path / built).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / built).write_text("x " + "PAWS" + "Doc" + " y\n")
    hits = offending_lines(tmp_path)
    assert sorted(h.split(":")[0] for h in hits) == ["a.txt", "b.py"]


MAC = ROOT / "mac"
CREDENTIALS_FILE = re.compile(re.escape("credentials" + ".json"))
NETWORK = (
    re.compile(r"\bURL" + "Session"),
    re.compile(r"\bNSURL" + "Connection"),
    re.compile(r"^\s*import\s+Network\b"),
    re.compile(r"\b" + "Authori" + r"zation\b"),
)


def mac_lines(root: Path, patterns) -> list[str]:
    """Every `relpath:line` under root matching one of patterns; skips `build/` at the top
    (the builds' scratch)."""
    if not root.is_dir():
        return []
    return scan(root, patterns, lambda rel: rel.parts[0] == "build")


def test_mac_never_names_the_credentials_file(tmp_path):
    assert mac_lines(MAC, [CREDENTIALS_FILE]) == []
    (tmp_path / "App").mkdir()
    (tmp_path / "App" / "a.swift").write_text('let p = "' + "credentials" + '.json"\n')
    (tmp_path / "build").mkdir()
    (tmp_path / "build" / "b.swift").write_text('let p = "' + "credentials" + '.json"\n')
    assert mac_lines(tmp_path, [CREDENTIALS_FILE]) == ["App/a.swift:1"]


def test_mac_has_no_url_session_or_authorization_header(tmp_path):
    assert mac_lines(MAC, NETWORK) == []
    planted = {
        "a.swift": "let s = URL" + "Session.shared\n",
        "b.swift": "import Foundation\nimport " + "Network\n",
        "c.swift": 'r.setValue(t, forHTTPHeaderField: "' + "Authori" + 'zation")\n',
        "d.m": "[NSURL" + "Connection new];\n",
        "fine.swift": "center.requestAuthori" + "zation(options: [.alert])\n"
                      "let network = Network" + "Status.up\n",
    }
    for name, text in planted.items():
        (tmp_path / name).write_text(text)
    assert mac_lines(tmp_path, NETWORK) == ["a.swift:1", "b.swift:2", "c.swift:1", "d.m:1"]
