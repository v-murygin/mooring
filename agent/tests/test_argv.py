"""The argv a session starts with, and the validation of a start or resume command."""
import json
import os
from pathlib import Path
from uuid import uuid4

import pytest

from wm_agent import argv as argv_mod
from wm_agent.argv import Refused
from wm_agent.config import AgentConfig

SID = "0b0e5d8a-6a43-4a7e-9f31-2f6c2c4b1d10"


def refused(fn, *args, **kwargs):
    with pytest.raises(Refused) as caught:
        fn(*args, **kwargs)
    assert caught.value.reason
    return caught.value.reason


def test_cwd_validation_refuses_symlink_escape_dotdot_outside_roots_and_a_file(tmp_path):
    root = tmp_path / "root"
    (root / "sub").mkdir(parents=True)
    outside = tmp_path / "outside"
    outside.mkdir()
    (root / "link").symlink_to(outside)
    (root / "file").write_text("x")
    (tmp_path / "x").mkdir()
    roots = [root]
    refused(argv_mod.resolve_cwd, str(root / "link"), roots)
    refused(argv_mod.resolve_cwd, str(root) + "/../x", roots)
    refused(argv_mod.resolve_cwd, "/etc", roots)
    refused(argv_mod.resolve_cwd, str(root / "file"), roots)
    refused(argv_mod.resolve_cwd, str(root / "missing"), roots)
    refused(argv_mod.resolve_cwd, "sub", roots)
    assert argv_mod.resolve_cwd(str(root), roots) == Path(os.path.realpath(root))
    assert argv_mod.resolve_cwd(str(root / "sub"), roots) == Path(os.path.realpath(root / "sub"))


def test_cwd_validation_expands_the_home_and_roots_through_symlinks(tmp_path, agent_env):
    (agent_env.home / "proj").mkdir()
    real_root = tmp_path / "real"
    real_root.mkdir()
    (tmp_path / "alias").symlink_to(real_root)
    assert argv_mod.resolve_cwd("~/proj", [Path("~")]) == \
        Path(os.path.realpath(agent_env.home / "proj"))
    assert argv_mod.resolve_cwd(str(real_root), [tmp_path / "alias"]) == \
        Path(os.path.realpath(real_root))


def test_prompt_starting_with_dash_or_subcommand_is_refused():
    assert argv_mod.DASH_DASH_ENDS_OPTIONS is False
    assert refused(argv_mod.check_text, "-x") == "starts with -"
    assert refused(argv_mod.check_text, "--help") == "starts with -"
    assert refused(argv_mod.check_text, "doctor") == "is a claude subcommand"
    assert refused(argv_mod.check_text, " doctor ") == "is a claude subcommand"
    argv_mod.check_text("doctor the tests")
    argv_mod.check_text("x -y")
    argv_mod.check_text(None)


def test_text_with_a_nul_byte_or_over_the_cap_is_refused():
    assert refused(argv_mod.check_text, "fix\x00it") == "contains a NUL byte"
    argv_mod.check_text("ü" * (argv_mod.TEXT_MAX_BYTES // 2))
    assert refused(argv_mod.check_text, "ü" * (argv_mod.TEXT_MAX_BYTES // 2) + "x") == \
        "is too long"
    assert refused(argv_mod.check_text, "half \ud800 pair") == "is not valid text"


def test_start_argv_puts_the_prompt_first():
    argv = argv_mod.start_argv(prompt="fix it", title="T", claude_session_id=SID,
                               model="opus", effort="high", permission_mode="auto")
    assert argv == ["claude", "fix it", "-n", "T", "--session-id", SID, "--model", "opus",
                    "--effort", "high", "--permission-mode", "auto"]
    bypass = argv_mod.start_argv(prompt="p", title=None, claude_session_id=SID, model="opus",
                                 effort="low", permission_mode="bypassPermissions")
    assert bypass[-1] == "--allow-dangerously-skip-permissions"
    bare = argv_mod.start_argv(prompt=None, title=None, claude_session_id=SID, model="opus",
                               effort="low", permission_mode="plan")
    assert bare[1] == "--session-id"
    titled = argv_mod.start_argv(prompt=None, title="T", claude_session_id=SID, model="opus",
                                 effort="low", permission_mode="plan")
    assert titled[1] == "-n"


def test_resume_argv_puts_the_message_first_and_omits_session_id():
    argv = argv_mod.resume_argv(message="go on", claude_session_id=SID, model="opus",
                                effort="high", permission_mode="manual", title="T")
    assert argv[:2] == ["claude", "go on"]
    assert argv[argv.index("--resume") + 1] == SID
    assert argv[argv.index("-n") + 1] == "T"
    assert argv == ["claude", "go on", "--resume", SID, "-n", "T", "--model", "opus",
                    "--effort", "high", "--permission-mode", "manual"]
    bare = argv_mod.resume_argv(message=None, claude_session_id=SID, model="opus",
                                effort="high", permission_mode="bypassPermissions")
    assert bare[1] == "--resume"
    assert bare[-1] == "--allow-dangerously-skip-permissions"
    for item in (argv, bare):
        assert "--session-id" not in item and "--fork-session" not in item


def test_local_argv_passes_the_owner_args_through():
    assert argv_mod.local_argv(["--model", "opus", "-x"]) == ["claude", "--model", "opus", "-x"]


def _config(root):
    return AgentConfig(roots=(root,), models=("opus", "sonnet"), forbidden_modes=("dontAsk",))


def _start(root, **over):
    args = {"session_id": 5, "generation": 0, "origin": "platform", "cwd": str(root),
            "model": "opus", "effort": "high", "permission_mode": "auto", "prompt": "hi",
            "title": "T", "claude_session_id": SID}
    args.update(over)
    return args


def test_validate_normalizes_and_refuses(tmp_path):
    config = _config(tmp_path)
    ok = argv_mod.validate(_start(tmp_path, claude_session_id=SID.upper(), switch_to=2), config)
    assert ok["claude_session_id"] == SID
    assert ok["cwd"] == Path(os.path.realpath(tmp_path))
    assert ok["switch_to"] == 2 and ok["prompt"] == "hi"
    resumed = argv_mod.validate(
        _start(tmp_path, resume_from=SID.upper(), claude_session_id=SID), config)
    assert resumed["resume_from"] == SID
    for bad in ({"permission_mode": "dontAsk"}, {"permission_mode": "default"},
                {"model": "haiku"}, {"effort": "ultra"}, {"claude_session_id": "nope"},
                {"resume_from": "nope"}, {"extra_args": ["-x"]}, {"session_id": "5"},
                {"session_id": True}, {"generation": -1}, {"prompt": "-x"},
                {"title": "doctor"}, {"title": "x" * 121}, {"switch_to": "2"},
                {"cwd": "/etc"}):
        refused(argv_mod.validate, _start(tmp_path, **bad), config)
    for missing in ("session_id", "generation", "cwd", "claude_session_id", "model"):
        args = _start(tmp_path)
        del args[missing]
        refused(argv_mod.validate, args, config)


def test_a_prompt_or_message_that_opens_with_model_or_effort_is_refused(tmp_path):
    # Typed or given as the positional prompt, `/model` and `/effort` save the Mac's default.
    config = _config(tmp_path)
    resume = {"session_id": 5, "generation": 2, "cwd": str(tmp_path), "model": "sonnet",
              "effort": "max", "permission_mode": "plan", "claude_session_id": str(uuid4())}
    for text in ("/model haiku", " /EFFORT x", "/model", "\u00a0/Model\u2003haiku\u00a0",
                 "/effort\nlow"):
        assert refused(argv_mod.validate, _start(tmp_path, prompt=text), config) == \
            "prompt must not start with /model or /effort"
        assert refused(argv_mod.validate, {**resume, "message": text}, config) == \
            "message must not start with /model or /effort"
    for text in ("/models", "use /model later", "/effortless go", "/review /model"):
        assert argv_mod.validate(_start(tmp_path, prompt=text), config)["prompt"] == text
    assert argv_mod.validate(_start(tmp_path, title="/model"), config)["title"] == "/model"


def test_validate_takes_a_resume_message_and_a_local_start(tmp_path):
    config = _config(tmp_path)
    resume = {"session_id": 5, "generation": 2, "cwd": str(tmp_path), "model": "sonnet",
              "effort": "max", "permission_mode": "plan", "message": "more",
              "claude_session_id": str(uuid4())}
    assert argv_mod.validate(resume, config)["message"] == "more"
    refused(argv_mod.validate, {**resume, "message": "doctor"}, config)
    local = {"session_id": 6, "generation": 0, "origin": "local", "cwd": str(tmp_path),
             "claude_session_id": SID, "extra_args": ["--model", "opus", "-x"]}
    assert argv_mod.validate(local, config)["extra_args"] == ["--model", "opus", "-x"]
    refused(argv_mod.validate, {**local, "extra_args": ["ok", 3]}, config)
    refused(argv_mod.validate, {**local, "extra_args": "-x"}, config)


NEW = "5d6a2f60-3c1e-4b8a-9d7e-1f2a3b4c5d6e"
DIR = "/state/attachments/cs-5"


GRANT = '{"permissions":{"additionalDirectories":["/state/attachments/cs-5"]}}'


def test_fork_argv_keeps_new_id_with_fork_session():
    # claude [prompt] --resume <src> --fork-session --session-id <new> [-n title]
    # --model --effort --permission-mode, then the folder grant
    argv = argv_mod.fork_argv(prompt="try b", source_id=SID, claude_session_id=NEW,
                              title="T (fork)", model="opus", effort="medium",
                              permission_mode="manual", add_dirs=[DIR])
    assert argv == ["claude", "try b", "--resume", SID, "--fork-session", "--session-id", NEW,
                    "-n", "T (fork)", "--model", "opus", "--effort", "medium",
                    "--permission-mode", "manual", "--settings", GRANT]
    bare = argv_mod.fork_argv(prompt=None, source_id=SID, claude_session_id=NEW, title=None,
                              model="opus", effort="low", permission_mode="bypassPermissions")
    assert bare[:6] == ["claude", "--resume", SID, "--fork-session", "--session-id", NEW]
    assert bare[-1] == "--allow-dangerously-skip-permissions" and "-n" not in bare


def test_every_argv_grants_the_folder_by_settings_not_add_dir():
    # Claude Code 2.1.330: `--add-dir` outside a trusted folder opens a dialog
    common = {"model": "opus", "effort": "high", "permission_mode": "bypassPermissions",
              "add_dirs": [DIR]}
    built = [
        argv_mod.start_argv(prompt="p", title="T", claude_session_id=SID, **common),
        argv_mod.resume_argv(message="m", claude_session_id=SID, title="T", **common),
        argv_mod.fork_argv(prompt="p", source_id=SID, claude_session_id=NEW, title="T",
                           **common),
        argv_mod.local_argv(["--continue"], [DIR]),
    ]
    for argv in built:
        assert argv[-2:] == ["--settings", GRANT] and argv.count("--settings") == 1
        assert "--add-dir" not in argv
        assert json.loads(argv[-1]) == {"permissions": {"additionalDirectories": [DIR]}}
    assert argv_mod.local_argv(["--model", "opus", "--", "-x"], [DIR]) == \
        ["claude", "--model", "opus", "--settings", GRANT, "--", "-x"]
    assert "--settings" not in argv_mod.start_argv(prompt="p", title=None,
                                                   claude_session_id=SID, model="opus",
                                                   effort="low", permission_mode="plan")


def test_local_argv_keeps_the_owners_own_settings():
    # of two `--settings` claude keeps the last: the owner's one wins
    for typed in (["--settings", "/home/s.json"], ["--settings=/home/s.json"]):
        assert argv_mod.local_argv(typed, [DIR]) == ["claude", *typed]
    # a `--settings` after `--` is prompt text, not an option
    assert argv_mod.local_argv(["--", "--settings"], [DIR]) == \
        ["claude", "--settings", GRANT, "--", "--settings"]


def test_validate_fork_from_uuid(tmp_path):
    config = _config(tmp_path)
    ok = argv_mod.validate(_start(tmp_path, fork_from=SID.upper(), worktree=True), config)
    assert ok["fork_from"] == SID and ok["worktree"] is True
    assert argv_mod.validate(_start(tmp_path, fork_from=None), config)["fork_from"] is None
    assert refused(argv_mod.validate, _start(tmp_path, fork_from="nope"), config) == \
        "fork_from is not a UUID"
    for bad in ("yes", 1, None):
        assert refused(argv_mod.validate, _start(tmp_path, worktree=bad), config) == \
            "worktree is not true or false"


def test_validate_fork_at_uuid_only_with_fork_from(tmp_path):
    config = _config(tmp_path)
    ok = argv_mod.validate(_start(tmp_path, fork_from=SID, fork_at=NEW.upper()), config)
    assert ok["fork_at"] == NEW and ok["fork_from"] == SID
    assert argv_mod.validate(_start(tmp_path, fork_from=SID, fork_at=None), config)[
        "fork_at"] is None
    assert refused(argv_mod.validate, _start(tmp_path, fork_from=SID, fork_at="nope"),
                   config) == "fork_at is not a UUID"
    assert refused(argv_mod.validate, _start(tmp_path, fork_at=NEW), config) == \
        "fork_at needs fork_from"


def test_validate_refuses_fork_with_resume_from(tmp_path):
    reason = refused(argv_mod.validate, _start(tmp_path, fork_from=SID, resume_from=NEW),
                     _config(tmp_path))
    assert reason == "fork_from cannot be combined with resume_from"
