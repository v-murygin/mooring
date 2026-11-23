import fnmatch
import re
import subprocess
from pathlib import Path

NAME = "mury" + "gin"
# The owner's first name: no file carries it, so it has no allowlist.
FIRST_NAME = "vl" + "ad"
ROOT = Path(__file__).resolve().parents[1]
MAC_BUILD = ("mac", "build")


def _rx(pattern: str) -> re.Pattern:
    return re.compile(pattern.replace("<NAME>", NAME), re.IGNORECASE)


# Kept for good: the domain, the bundle id and labels, the owner's GitHub account.
PERMANENT: tuple[tuple[str, re.Pattern], ...] = (
    ("*", _rx(r"agents\.<NAME>\.app")),
    ("*", _rx(r"com\.<NAME>\.workflow-<NAME>\.(app|agent|watchdog)")),
    ("*", _rx(r"v-<NAME>/tether")),
    ("panel/tests/*", _rx(r"evil\.<NAME>\.app")),
    ("panel/wm_panel/access.py", _rx(r"\*\.<NAME>\.app")),
    ("docs/deploy.md", _rx(r"(\*|api)\.<NAME>\.app|\b<NAME>\.app")),
)

# Kept for the current phase only; this list only shrinks.
LEGACY: tuple[tuple[str, re.Pattern], ...] = (
    ("*", _rx(r"\.config/workflow-<NAME>")),
    ("*", _rx(r"\.local/state/workflow-<NAME>")),
    ("*", _rx(r"workflow-<NAME>-(agent|watchdog)\.(out|err)\.log")),
    ("*", _rx(r"wm-<NAME>")),
    ("docs/operations.md", _rx(
        r"uv tool uninstall workflow-<NAME>|\(uv tool dir\)/workflow-<NAME>"
        r"|Workflow <NAME>\.app")),
)

NAME_RX = re.compile(f"{NAME}|{FIRST_NAME}", re.IGNORECASE)


def candidate_files(root: Path) -> list[Path]:
    """What a commit would carry: tracked and untracked-not-ignored files, minus mac/build."""
    out = subprocess.run(
        ["git", "ls-files", "-z", "--cached", "--others", "--exclude-standard"],
        cwd=root, check=True, capture_output=True).stdout
    paths = []
    for raw in sorted(set(out.decode("utf-8", "surrogateescape").split("\0"))):
        if not raw:
            continue
        rel = Path(raw)
        if rel.parts[:2] == MAC_BUILD or not (root / rel).is_file():
            continue
        paths.append(root / rel)
    return paths


def _strip(line: str, rel: str, entries) -> str:
    for glob, pattern in entries:
        if fnmatch.fnmatchcase(rel, glob):
            line = pattern.sub("", line)
    return line


def _hits(root: Path, entries) -> list[str]:
    hits: list[str] = []
    for path in candidate_files(root):
        rel = path.relative_to(root).as_posix()
        if NAME_RX.search(_strip(rel, rel, entries)):
            hits.append(rel)
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            if NAME_RX.search(_strip(line, rel, entries)):
                hits.append(f"{rel}:{number}")
    return hits


def offending(root: Path) -> list[str]:
    """`relpath:line` for content and `relpath` for a path name, past both allowlists."""
    return _hits(root, PERMANENT + LEGACY)


def _git_repo(path: Path) -> Path:
    subprocess.run(["git", "init", "-q"], cwd=path, check=True)
    return path


def test_no_old_name_outside_the_allowlist():
    hits = offending(ROOT)
    assert hits == [], "\n".join(hits)


def test_guard_catches_content_and_path_names(tmp_path):
    repo = _git_repo(tmp_path)
    (repo / "a.txt").write_text(f"the {NAME} tool\n")
    (repo / f"{NAME}-dir").mkdir()
    (repo / f"{NAME}-dir" / "b.txt").write_text("fine\n")
    (repo / "perm.txt").write_text(f"host agents.{NAME}.app\n")
    (repo / "legacy.txt").write_text(f"~/.config/workflow-{NAME}\n")
    assert sorted(offending(repo)) == ["a.txt:1", f"{NAME}-dir/b.txt"]


def test_guard_catches_the_first_name_too(tmp_path):
    repo = _git_repo(tmp_path)
    (repo / "chat.py").write_text(f'TITLE = "{FIRST_NAME.title()} (@{FIRST_NAME})"\n')
    (repo / "home.txt").write_text(f"/Users/{FIRST_NAME}/src\n")
    (repo / "fine.txt").write_text("Ann Lee (@ann)\n")
    assert sorted(offending(repo)) == ["chat.py:1", "home.txt:1"]


def test_exceptions_remove_only_their_match(tmp_path):
    repo = _git_repo(tmp_path)
    (repo / "a.txt").write_text(f"see agents.{NAME}.app and Workflow {NAME}\n")
    assert offending(repo) == ["a.txt:1"]


def test_every_allowlist_entry_still_matches_something():
    files = [(p.relative_to(ROOT).as_posix(), p) for p in candidate_files(ROOT)]
    texts = {}
    for rel, path in files:
        try:
            texts[rel] = path.read_text(encoding="utf-8").splitlines()
        except (UnicodeDecodeError, OSError):
            continue
    dead = [
        f"{glob} {pattern.pattern}" for glob, pattern in LEGACY
        if not any(fnmatch.fnmatchcase(rel, glob) and pattern.search(line)
                   for rel, lines in texts.items() for line in lines)
    ]
    assert dead == [], "\n".join(dead)


def test_untracked_new_file_is_scanned_and_ignored_one_is_not(tmp_path):
    repo = _git_repo(tmp_path)
    (repo / ".gitignore").write_text("ignored.txt\n")
    (repo / "new.txt").write_text(f"{NAME}\n")
    (repo / "ignored.txt").write_text(f"{NAME}\n")
    assert offending(repo) == ["new.txt:1"]
