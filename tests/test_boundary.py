import re
from pathlib import Path

FORBIDDEN = (
    re.compile("paws" + "doc", re.IGNORECASE),
    re.compile(r"\bp" + r"d[-_]", re.IGNORECASE),
)
SKIP_DIRS = {".git", ".worktrees", ".venv", "node_modules", "dist",
             "__pycache__", ".pytest_cache", ".ruff_cache"}
ROOT = Path(__file__).resolve().parents[1]


def offending_lines(root: Path) -> list[str]:
    """Every `relpath:line` under root matching a forbidden pattern; walks the
    filesystem (tracked and untracked files), skips SKIP_DIRS and files that are
    not UTF-8 text."""
    hits: list[str] = []
    for path in sorted(root.rglob("*")):
        rel = path.relative_to(root)
        if any(part in SKIP_DIRS for part in rel.parts) or not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for number, line in enumerate(text.splitlines(), start=1):
            if any(pattern.search(line) for pattern in FORBIDDEN):
                hits.append(f"{rel}:{number}")
    return hits


def test_no_forbidden_name_anywhere():
    hits = offending_lines(ROOT)
    assert hits == [], "\n".join(hits)


def test_the_boundary_test_catches_both_patterns(tmp_path):
    (tmp_path / "a.txt").write_text("x " + "PAWS" + "Doc" + " y\n")
    (tmp_path / "b.py").write_text("name = '" + "p" + "d-core'\n")
    (tmp_path / "c.md").write_text("fine\n")
    hits = offending_lines(tmp_path)
    assert sorted(h.split(":")[0] for h in hits) == ["a.txt", "b.py"]
