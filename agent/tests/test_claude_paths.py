"""Where Claude Code keeps a folder's conversations."""
from pathlib import Path

from wm_agent import claude_paths
from wm_agent.claude_paths import config_dir, encode_project, project_dir_for, transcript_for

ID = "0b6e5a52-7f43-4c55-9d0e-8a0f1c2d3e4f"


def test_project_dir_encoding_matches_claude_for_spaces_dots_and_unicode():
    assert encode_project("/Users/a/video production/v1.2") == "-Users-a-video-production-v1-2"
    assert encode_project("/private/tmp/claude-501/x") == "-private-tmp-claude-501-x"
    assert encode_project("/Users/a/Проект ü") == "-Users-a-" + "-" * 8
    assert encode_project("/Users/a/x🙂") == "-Users-a-x--"


def test_encode_project_makes_the_path_absolute_first(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    assert encode_project("sub") == encode_project(str(tmp_path / "sub"))


def test_config_dir_follows_claude_config_dir_or_home(monkeypatch, agent_env):
    monkeypatch.setenv("CLAUDE_CONFIG_DIR", "/elsewhere/c")
    assert config_dir() == Path("/elsewhere/c")
    monkeypatch.delenv("CLAUDE_CONFIG_DIR")
    assert config_dir() == agent_env.home / ".claude"


def test_project_dir_for_is_under_projects(agent_env):
    assert project_dir_for("/Users/a/b c") == agent_env.home / ".claude" / "projects" / "-Users-a-b-c"


def test_transcript_for_prefers_the_computed_path_then_any_project_dir(agent_env):
    computed = project_dir_for("/w/app") / f"{ID}.jsonl"
    assert transcript_for("/w/app", ID) == computed
    other = config_dir() / "projects" / "-w-other"
    other.mkdir(parents=True)
    (other / f"{ID}.jsonl").write_text("{}\n")
    assert transcript_for("/w/app", ID) == other / f"{ID}.jsonl"
    computed.parent.mkdir(parents=True)
    computed.write_text("{}\n")
    assert transcript_for("/w/app", ID) == computed


def test_the_port_names_its_source():
    head = Path(claude_paths.__file__).read_text().splitlines()[0]
    assert head.startswith('"""Adapted from slopus/happy@')
    assert "packages/happy-cli/src/claude/utils/path.ts (MIT)" in head
