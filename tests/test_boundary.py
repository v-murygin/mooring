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


GH_TOKEN = (
    re.compile(r"\bauth\b[\"'\s,]*\btoken\b"),
    re.compile(r"\bGH_" + r"TOKEN\b"),
)
SWIFT_STRING = re.compile(r'"(?:[^"\\\n]|\\.)*"')


def swift_literal_pairs(root: Path, word: str) -> list[tuple[str, str | None]]:
    """(`relpath:line`, the next literal on any line or None) for every Swift string literal
    `"<word>"` under root."""
    pairs = []
    for path in sorted(root.rglob("*.swift")):
        rel = path.relative_to(root)
        if rel.parts[0] == "build" or any(part in SKIP_DIRS for part in rel.parts):
            continue
        text = path.read_text(encoding="utf-8")
        literals = list(SWIFT_STRING.finditer(text))
        for index, literal in enumerate(literals):
            if literal.group() == f'"{word}"':
                following = literals[index + 1].group() if index + 1 < len(literals) else None
                pairs.append((f"{rel}:{text.count(chr(10), 0, literal.start()) + 1}", following))
    return pairs


def gh_token_reads(root: Path) -> list[str]:
    """The gh token on one line of any file, or a Swift `"auth"` literal followed by `"token"`."""
    split = {hit for hit, following in swift_literal_pairs(root, "auth")
             if following == '"' + 'token"'}
    return sorted(set(mac_lines(root, GH_TOKEN)) | split)


def test_mac_never_reads_the_gh_token(tmp_path):
    assert gh_token_reads(MAC) == []
    planted = {
        "a.swift": 'let argv = ["auth", "' + 'token"]\n',
        "b.swift": 'env["GH_' + 'TOKEN"] = t\n',
        "c.sh": "gh auth " + "token\n",
        "d.swift": 'let argv = ["auth",\n    "' + 'token"]\n',
        "fine.swift": 'let argv = ["auth", "status"]\nlet tokenFile = "x"\n',
    }
    for name, text in planted.items():
        (tmp_path / name).write_text(text)
    assert gh_token_reads(tmp_path) == ["a.swift:1", "b.swift:1", "c.sh:1", "d.swift:1"]


def gh_release_misuses(root: Path) -> list[str]:
    """Every `relpath:line` of a Swift string literal `"release"` whose next literal is
    neither `"view"` nor `"download"`."""
    return [hit for hit, following in swift_literal_pairs(root, "release")
            if following not in ('"view"', '"download"')]


def test_gh_is_only_asked_for_release_view_or_download(tmp_path):
    assert gh_release_misuses(MAC) == []
    planted = {
        "a.swift": 'let argv = ["release", "view", "-R", repo]\n'
                   'let more = ["release",\n    "download", tag]\n',
        "b.swift": 'let argv = ["release", "delete", tag]\n',
        "c.swift": 'let argv = ["release", "create"]\nlet last = "release"\n',
    }
    for name, text in planted.items():
        (tmp_path / name).write_text(text)
    assert gh_release_misuses(tmp_path) == ["b.swift:1", "c.swift:1", "c.swift:2"]


# AppleScript keywords ignore case.
ADMIN_SCRIPT = (re.compile(r"do\s+shell\s+" + "script", re.IGNORECASE),
                re.compile(r"with\s+administrator\s+" + "privileges", re.IGNORECASE))
ADMIN_SCRIPT_FILE = Path("WMKit/Sources/WMKit/Lid/RemoteAccess.swift")


def admin_script_files(root: Path) -> list[str]:
    """Swift files other than the lid's one script file that name the admin prompt."""
    files = {hit.rsplit(":", 1)[0] for hit in mac_lines(root, ADMIN_SCRIPT)}
    return sorted(name for name in files
                  if name.endswith(".swift") and Path(name) != ADMIN_SCRIPT_FILE)


def test_admin_script_lives_in_one_file(tmp_path):
    assert admin_script_files(MAC) == []
    lid = tmp_path / ADMIN_SCRIPT_FILE
    lid.parent.mkdir(parents=True)
    lid.write_text('static let disable = "do shell ' + 'script \\"/usr/bin/pmset disablesleep 1\\" '
                   'with administrator ' + 'privileges"\n')
    (tmp_path / "Other.swift").write_text('let s = "do shell ' + 'script \\"id\\""\n')
    (tmp_path / "Mixed.swift").write_text('let s = "Do Shell ' + 'Script \\"id\\" With '
                                          'Administrator ' + 'Privileges"\n')
    (tmp_path / "Notes.md").write_text("do shell " + "script is used for the lid\n")
    assert admin_script_files(tmp_path) == ["Mixed.swift", "Other.swift"]


SWIFT_IMPORT = re.compile(
    r"^\s*(?:@\w+\s+)*import\s+(?:(?:struct|class|enum|protocol|func|var|let|typealias)\s+)?"
    r"(\w+)", re.MULTILINE)
LAUNCHER_SOURCES = Path("WMKit/Sources/AgentLauncher")


def launcher_networking(root: Path) -> list[str]:
    """Every import in the launcher's sources other than Darwin or Foundation, and every
    use of URL sessions there."""
    folder = root / LAUNCHER_SOURCES
    if not folder.is_dir():
        return []
    hits = []
    for path in sorted(folder.rglob("*.swift")):
        text = path.read_text(encoding="utf-8")
        hits += [f"{path.name}: import {module}" for module in SWIFT_IMPORT.findall(text)
                 if module not in ("Darwin", "Foundation")]
        if re.search(r"\bURL" + "Session", text):
            hits.append(f"{path.name}: URL" + "Session")
    return hits


def test_launcher_imports_no_networking(tmp_path):
    assert launcher_networking(MAC) == []
    folder = tmp_path / LAUNCHER_SOURCES
    folder.mkdir(parents=True)
    (folder / "main.swift").write_text("import Darwin\n@preconcurrency import Foundation\n")
    assert launcher_networking(tmp_path) == []
    (folder / "net.swift").write_text("import " + "Network\nimport struct os.Logger\n"
                                      "let s = URL" + "Session.shared\n")
    assert launcher_networking(tmp_path) == [
        "net.swift: import " + "Network", "net.swift: import os", "net.swift: URL" + "Session"]


def code_files_naming(root: Path, pattern: re.Pattern) -> list[str]:
    """Every text file under root other than Markdown (docs name the column by design) whose
    text matches pattern; skips `mac/build`."""
    files = set()
    for hit in scan(root, [pattern], lambda rel: rel.parts[:2] == MAC_BUILD
                    or rel.suffix == ".md"):
        files.add(hit.rsplit(":", 1)[0])
    return sorted(files)


def outside(files: list[str], allowed: tuple[str, ...], tests: str = "core/tests/") -> list[str]:
    return [name for name in files if name not in allowed and not name.startswith(tests)
            and name != "tests/test_boundary.py"]


AESGCM = re.compile(r"\bAES" + r"GCM\b")
# Web Push payloads are AES-GCM by RFC 8291, with the browser's key, not a stored secret.
AESGCM_OWNERS = ("core/wm_core/secrets.py", "panel/wm_panel/webpush.py",
                 "panel/tests/test_webpush.py")
TOKEN_ENC = re.compile(r"\btoken" + r"_enc\b")
TOKEN_ENC_OWNERS = ("db/schema.sql", "core/wm_core/secrets.py", "core/wm_core/telegram_bot.py")


def test_aesgcm_only_in_core_secrets(tmp_path):
    assert outside(code_files_naming(ROOT, AESGCM), AESGCM_OWNERS) == []
    for rel in ("core/wm_core/secrets.py", "core/tests/test_secrets.py", "core/wm_core/api.py",
                "telegram/wm_telegram/bot.py", "docs/security.md", "mac/Contract/x.json"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("from x import AES" + "GCM\n")
    assert outside(code_files_naming(tmp_path, AESGCM), AESGCM_OWNERS) == [
        "core/wm_core/api.py", "mac/Contract/x.json", "telegram/wm_telegram/bot.py"]


def test_token_enc_only_in_its_owners(tmp_path):
    assert outside(code_files_naming(ROOT, TOKEN_ENC), TOKEN_ENC_OWNERS) == []
    for rel in (*TOKEN_ENC_OWNERS, "core/tests/test_telegram_bot.py", "core/wm_core/outbox.py",
                "panel/wm_panel/telegram_shim.py", "panel/web/src/api/telegram.ts", "AGENTS.md",
                "core/tests/fixtures/x.json", "mac/Contract/x.json", "core/Dockerfile"):
        (tmp_path / rel).parent.mkdir(parents=True, exist_ok=True)
        (tmp_path / rel).write_text("row['token" + "_enc']\n")
    assert outside(code_files_naming(tmp_path, TOKEN_ENC), TOKEN_ENC_OWNERS) == [
        "core/Dockerfile", "core/wm_core/outbox.py", "mac/Contract/x.json",
        "panel/web/src/api/telegram.ts", "panel/wm_panel/telegram_shim.py"]
