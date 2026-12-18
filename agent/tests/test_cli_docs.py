"""`docs/reference/cli.md` covers every `mooring` command and names no other."""
import re
from pathlib import Path

import pytest

from wm_agent import cli

CLI_DOC = Path(__file__).resolve().parents[2] / "docs" / "reference" / "cli.md"


def _headings() -> list[str]:
    return re.findall(r"^## (.+)$", CLI_DOC.read_text(encoding="utf-8"), re.MULTILINE)


@pytest.mark.parametrize("command", sorted(cli.COMMANDS))
def test_every_command_has_a_section_in_the_cli_reference(command):
    assert any(f"`mooring {command}`" in heading for heading in _headings()), command


def test_every_section_names_a_command():
    named = [name for heading in _headings() for name in re.findall(r"`mooring (\S+)`", heading)]
    assert named
    assert [name for name in named if name not in cli.COMMANDS] == []

