"""Every `tether` command is documented in `docs/reference/cli.md`."""
import re
from pathlib import Path

import pytest

from wm_agent import cli

CLI_DOC = Path(__file__).resolve().parents[2] / "docs" / "reference" / "cli.md"


@pytest.mark.parametrize("command", sorted(cli.COMMANDS))
def test_every_command_has_a_section_in_the_cli_reference(command):
    headings = re.findall(r"^## (.+)$", CLI_DOC.read_text(encoding="utf-8"), re.MULTILINE)
    assert any(f"`tether {command}`" in heading for heading in headings), command

