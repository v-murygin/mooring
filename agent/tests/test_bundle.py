"""The agent inside Mooring.app: found from its interpreter's path, linked from ~/.local/bin."""
import os
from pathlib import Path

import pytest

from wm_agent import bundle


def make_app(tmp_path: Path) -> Path:
    agent = tmp_path / "Applications" / "Mooring.app" / "Contents" / "Resources" / "agent"
    (agent / "python" / "bin").mkdir(parents=True)
    (agent / "bin").mkdir()
    (agent / "python" / "bin" / "python3.13").write_text("")
    (agent / "bin" / "mooring").write_text("#!/bin/sh\n")
    return agent


def test_the_bundled_interpreter_names_its_agent_dir(tmp_path):
    agent = make_app(tmp_path)
    link = agent / "python" / "bin" / "python3"
    link.symlink_to("python3.13")
    assert bundle.agent_dir(str(link)) == agent
    assert bundle.agent_dir(str(agent / "python" / "bin" / "python3.13")) == agent


@pytest.mark.parametrize("path", [
    "/opt/homebrew/bin/python3.15",
    "/Users/x/.local/share/uv/tools/mooring/bin/python",
    "/Users/x/Contents/Resources/agent/python/bin/python3",   # no .app above it
])
def test_any_other_interpreter_is_not_bundled(path):
    assert bundle.agent_dir(path) is None


def test_link_replaces_a_uv_link_in_one_rename(tmp_path):
    agent = make_app(tmp_path)
    bin_dir = tmp_path / "home" / ".local" / "bin"
    bin_dir.mkdir(parents=True)
    uv_mooring = tmp_path / "uv" / "mooring"
    uv_mooring.parent.mkdir()
    uv_mooring.write_text("")
    (bin_dir / "mooring").symlink_to(uv_mooring)
    links = bundle.link(agent, bin_dir)
    assert links == [bin_dir / "mooring", bin_dir / "wm"]
    for path in links:
        assert os.readlink(path) == str(agent / "bin" / "mooring")
    assert not list(bin_dir.glob(".*"))


def test_link_refuses_a_regular_file(tmp_path):
    agent = make_app(tmp_path)
    bin_dir = tmp_path / "local-bin"
    bin_dir.mkdir()
    (bin_dir / "mooring").write_text("mine")
    with pytest.raises(bundle.NotALink):
        bundle.link(agent, bin_dir)
    assert (bin_dir / "mooring").read_text() == "mine"
