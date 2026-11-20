"""The stdlib-only guard: the telegram image installs nothing.

This is the only mechanical check that the container will boot at all. These
tests run under a venv that may carry more than the image does, so a leftover
`import psycopg` passes every other test in the suite and fails only in
production - where the failure mode is a poll thread that dies on import and a
bot that stops answering without saying why.

It reads the imports, not the text. A substring scan for the forbidden names
goes red on clean code (a docstring saying the module has no database import),
so whoever ran it would weaken it, and a weakened check is what lets the real
regression through. Every import must resolve to the standard library or to
this package; nothing else is installed.
"""

import ast
import pathlib
import sys

import pytest

# Located on disk rather than through an import: a collection error naming
# ModuleNotFoundError is a worse answer than a check that says which file
# imports what.
PACKAGE = pathlib.Path(__file__).resolve().parents[1] / "wm_telegram"
PACKAGE_NAME = PACKAGE.name
SOURCES = sorted(PACKAGE.glob("*.py"))


def _imported_roots(path):
    """Every top-level module name `path` imports. Relative imports are ours."""
    tree = ast.parse(path.read_text(), filename=str(path))
    roots = []
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            roots.extend(alias.name.split(".")[0] for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:  # `from . import x` / `from .core import y` - ours
                continue
            roots.append((node.module or "").split(".")[0])
    return roots


def test_the_package_has_sources_to_check():
    # A glob that silently matched nothing would make every case below vacuous.
    assert {p.name for p in SOURCES} >= {
        "core.py", "main.py", "bot.py", "delivery.py", "tgapi.py"}


@pytest.mark.parametrize("path", SOURCES, ids=[p.name for p in SOURCES])
def test_every_import_is_stdlib_or_this_package(path):
    allowed = sys.stdlib_module_names | {PACKAGE_NAME}
    foreign = sorted({r for r in _imported_roots(path) if r not in allowed})
    assert not foreign, (
        f"{path.name} imports {foreign}, which the telegram image does not "
        f"install - the container would die on import"
    )
