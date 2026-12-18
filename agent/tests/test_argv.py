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
NEW = "5d6a2f60-3c1e-4b8a-9d7e-1f2a3b4c5d6e"
DIR = "/state/attachments/cs-5"
GRANT = '{"permissions":{"additionalDirectories":["/state/attachments/cs-5"]}}'
HEADLESS = ["claude", "-p", "--input-format", "stream-json", "--output-format", "stream-json",
            "--verbose", "--replay-user-messages", "--permission-prompt-tool", "stdio"]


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


def test_text_over_the_cap_or_not_valid_is_refused():
    argv_mod.check_text("ü" * (argv_mod.TEXT_MAX_BYTES // 2))
    assert refused(argv_mod.check_text, "ü" * (argv_mod.TEXT_MAX_BYTES // 2) + "x") == \
        "is too long"
    assert refused(argv_mod.check_text, "half \ud800 pair") == "is not valid text"
    # owner text is never argv: a dash, a subcommand name or a NUL is just text
    for text in ("-x", "--help", "doctor", "fix\x00it", "line\nbreak $(x) ';'", None):
        argv_mod.check_text(text)


def test_mode_names_map_to_claude_and_back():
    assert argv_mod.PERMISSION_MODES == ("ask", "auto_edit", "plan", "auto", "allowed_only",
                                         "full")
    assert argv_mod.CLAUDE_MODE == {"ask": "manual", "auto_edit": "acceptEdits", "plan": "plan",
                                    "auto": "auto", "allowed_only": "dontAsk",
                                    "full": "bypassPermissions"}
    for mode, claude in argv_mod.CLAUDE_MODE.items():
        assert argv_mod.MOORING_MODE[claude] == mode
    assert argv_mod.MOORING_MODE["default"] == "ask"


def _claude(**over):
    args = {"mode": "full", "model": "opus", "effort": "high", "agent_session_id": SID,
            "resume_from": None, "fork": False, "add_dirs": (), "allow_full": True}
    args.update(over)
    return argv_mod.claude_argv(**args)


def test_claude_argv_new():
    argv = _claude()
    assert argv[:len(HEADLESS)] == HEADLESS
    assert argv[len(HEADLESS):] == ["--permission-mode", "bypassPermissions",
                                    "--allow-dangerously-skip-permissions", "--model", "opus",
                                    "--effort", "high", "--session-id", SID]
    for mode, claude in argv_mod.CLAUDE_MODE.items():
        built = _claude(mode=mode)
        assert built[built.index("--permission-mode") + 1] == claude
        # the flag only makes `full` available, so a live switch to it works in any mode
        assert "--allow-dangerously-skip-permissions" in built
        assert "--allow-dangerously-skip-permissions" not in _claude(mode=mode, allow_full=False)


def test_claude_argv_replays_user_messages():
    # each prompt comes back on stdout with its transcript uuid, so its live chat item has the
    # transcript's id and `fork_at`
    for argv in (_claude(), _claude(resume_from=SID),
                 _claude(agent_session_id=NEW, resume_from=SID, fork=True)):
        assert argv.count("--replay-user-messages") == 1
        assert argv.index("--replay-user-messages") == argv.index("--verbose") + 1


def test_claude_argv_effort_only_when_given():
    argv = _claude(effort=None)
    assert "--effort" not in argv and argv[argv.index("--model") + 1] == "opus"


def test_claude_argv_resume():
    argv = _claude(mode="ask", resume_from=SID)
    assert argv[:len(HEADLESS)] == HEADLESS
    assert argv[-2:] == ["--resume", SID]
    assert "--session-id" not in argv and "--fork-session" not in argv
    assert argv[argv.index("--permission-mode") + 1] == "manual"


def test_claude_argv_fork():
    argv = _claude(agent_session_id=NEW, resume_from=SID, fork=True)
    assert argv[:len(HEADLESS)] == HEADLESS
    assert argv[-5:] == ["--resume", SID, "--fork-session", "--session-id", NEW]


def test_claude_argv_carries_no_owner_text():
    # the prompt and the title go over the protocol: no positional prompt, no `--name`
    flags = {"-p", "--input-format", "--output-format", "--verbose", "--replay-user-messages",
             "--permission-prompt-tool",
             "--permission-mode", "--allow-dangerously-skip-permissions", "--model", "--effort",
             "--session-id", "--resume", "--fork-session"}
    values = {"stream-json", "stdio", "bypassPermissions", "opus", "high", SID, NEW}
    for argv in (_claude(), _claude(resume_from=SID),
                 _claude(agent_session_id=NEW, resume_from=SID, fork=True)):
        assert set(argv[1:]) <= flags | values


def test_every_argv_grants_the_folder_by_settings_not_add_dir():
    # Claude Code 2.1.330: `--add-dir` outside a trusted folder opens a dialog
    dirs = (Path(DIR),)
    built = [_claude(add_dirs=dirs), _claude(resume_from=SID, add_dirs=dirs),
             _claude(agent_session_id=NEW, resume_from=SID, fork=True, add_dirs=dirs)]
    for argv in built:
        assert argv.count("--settings") == 1 and "--add-dir" not in argv
        grant = argv[argv.index("--settings") + 1]
        assert grant == GRANT
        assert json.loads(grant) == {"permissions": {"additionalDirectories": [DIR]}}
    assert "--settings" not in _claude()


class Models:
    """`agents_probe.Catalog`'s lookups over a fixed table: `{agent: {model: efforts}}`."""

    def __init__(self, table):
        self.table = table

    def models(self, agent):
        return tuple(self.table.get(agent, {}))

    def efforts(self, agent, model):
        return tuple(self.table.get(agent, {}).get(model, ()))


CATALOG = Models({"claude": {"opus": (), "sonnet": ()}})


def _config(root):
    return AgentConfig(roots=(root,), forbidden_modes=("allowed_only",))


def _start(root, **over):
    args = {"session_id": 5, "generation": 0, "origin": "platform", "agent": "claude",
            "cwd": str(root), "model": "opus", "effort": "high", "permission_mode": "auto",
            "prompt": "hi", "title": "T", "agent_session_id": SID}
    args.update(over)
    return args


def test_validate_normalizes_and_refuses(tmp_path):
    config = _config(tmp_path)
    ok = argv_mod.validate(_start(tmp_path, agent_session_id=SID.upper(), account=2), config,
                           CATALOG)
    assert ok["agent_session_id"] == SID
    assert ok["cwd"] == Path(os.path.realpath(tmp_path))
    assert ok["account"] == 2 and ok["prompt"] == "hi"
    assert argv_mod.validate(_start(tmp_path, account=None), config, CATALOG)["account"] is None
    assert argv_mod.validate(_start(tmp_path), config, CATALOG)["account"] is None
    resumed = argv_mod.validate(
        _start(tmp_path, resume_from=SID.upper(), agent_session_id=SID), config, CATALOG)
    assert resumed["resume_from"] == SID
    for bad in ({"permission_mode": "allowed_only"}, {"permission_mode": "default"},
                {"model": "haiku"}, {"effort": "ultra"}, {"agent_session_id": "nope"},
                {"resume_from": "nope"}, {"session_id": "5"}, {"session_id": True},
                {"generation": -1}, {"prompt": 3}, {"account": "2"}, {"account": 0},
                {"account": True}, {"cwd": "/etc"}):
        refused(argv_mod.validate, _start(tmp_path, **bad), config, CATALOG)
    for missing in ("session_id", "generation", "cwd", "agent_session_id", "model"):
        args = _start(tmp_path)
        del args[missing]
        refused(argv_mod.validate, args, config, CATALOG)
    # neither the title nor the prompt is argv, so neither has an argv rule
    loose = argv_mod.validate(_start(tmp_path, prompt="-x", title="doctor " * 40), config, CATALOG)
    assert loose["prompt"] == "-x" and loose["title"] == "doctor " * 40


def test_validate_refuses_claude_mode_names(tmp_path):
    config = AgentConfig(roots=(tmp_path,), forbidden_modes=())
    for claude in ("manual", "acceptEdits", "dontAsk", "bypassPermissions"):
        assert refused(argv_mod.validate, _start(tmp_path, permission_mode=claude),
                       config, CATALOG) == "bad_permission_mode"
    for mode in argv_mod.PERMISSION_MODES:
        assert argv_mod.validate(_start(tmp_path, permission_mode=mode),
                                 config, CATALOG)["permission_mode"] == mode


def test_validate_model_from_catalog(tmp_path):
    config = _config(tmp_path)
    catalog = Models({"claude": {"opus": ("low", "high"), "haiku": ()}})
    ok = argv_mod.validate(_start(tmp_path, model="opus", effort="low"), config, catalog)
    assert (ok["model"], ok["effort"]) == ("opus", "low")
    assert refused(argv_mod.validate, _start(tmp_path, model="sonnet"), config,
                   catalog) == "unknown_model"
    assert refused(argv_mod.validate, _start(tmp_path, model=["opus"]), config,
                   catalog) == "unknown_model"
    assert refused(argv_mod.validate, _start(tmp_path, model="opus", effort="max"), config,
                   catalog) == "bad_effort"
    # a model with no effort levels takes Mooring's own
    assert argv_mod.validate(_start(tmp_path, model="haiku", effort="max"), config,
                             catalog)["effort"] == "max"
    assert refused(argv_mod.validate, _start(tmp_path, model="haiku", effort="ultra"), config,
                   catalog) == "bad_effort"
    assert refused(argv_mod.validate, _start(tmp_path), config, Models({})) == \
        "models_unknown"


def test_validate_refuses_unknown_agent(tmp_path):
    config = _config(tmp_path)
    for agent in ("gemini", "Claude", "", 1, None):
        assert refused(argv_mod.validate, _start(tmp_path, agent=agent), config, CATALOG) == \
            "unknown_agent"
    args = _start(tmp_path)
    del args["agent"]
    assert refused(argv_mod.validate, args, config, CATALOG) == "missing_agent"


def test_a_prompt_or_message_that_opens_with_model_or_effort_is_refused(tmp_path):
    # `/model` and `/effort` save the Mac's default model or effort.
    config = _config(tmp_path)
    resume = {"session_id": 5, "generation": 2, "agent": "claude", "cwd": str(tmp_path),
              "model": "sonnet", "effort": "max", "permission_mode": "plan",
              "agent_session_id": str(uuid4())}
    for text in ("/model haiku", " /EFFORT x", "/model", " /Model haiku ",
                 "/effort\nlow"):
        assert refused(argv_mod.validate, _start(tmp_path, prompt=text), config, CATALOG) == \
            "prompt must not start with /model or /effort"
        assert refused(argv_mod.validate, {**resume, "message": text}, config, CATALOG) == \
            "message must not start with /model or /effort"
    for text in ("/models", "use /model later", "/effortless go", "/review /model"):
        assert argv_mod.validate(_start(tmp_path, prompt=text), config, CATALOG)["prompt"] == text
    assert argv_mod.validate(_start(tmp_path, title="/model"), config, CATALOG)["title"] == "/model"


def test_validate_takes_a_resume_message(tmp_path):
    config = _config(tmp_path)
    resume = {"session_id": 5, "generation": 2, "agent": "claude", "cwd": str(tmp_path),
              "model": "sonnet", "effort": "max", "permission_mode": "plan", "message": "more",
              "agent_session_id": str(uuid4())}
    assert argv_mod.validate(resume, config, CATALOG)["message"] == "more"
    assert argv_mod.validate({**resume, "message": "doctor"}, config, CATALOG)["message"] == "doctor"
    assert refused(argv_mod.validate, {**resume, "message": "x" * (argv_mod.TEXT_MAX_BYTES + 1)},
                   config, CATALOG) == "message is too long"


def test_validate_fork_from_uuid(tmp_path):
    config = _config(tmp_path)
    ok = argv_mod.validate(_start(tmp_path, fork_from=SID.upper(), worktree=True), config, CATALOG)
    assert ok["fork_from"] == SID and ok["worktree"] is True
    assert argv_mod.validate(_start(tmp_path, fork_from=None), config, CATALOG)["fork_from"] is None
    assert refused(argv_mod.validate, _start(tmp_path, fork_from="nope"), config, CATALOG) == \
        "fork_from is not a UUID"
    for bad in ("yes", 1, None):
        assert refused(argv_mod.validate, _start(tmp_path, worktree=bad), config, CATALOG) == \
            "worktree is not true or false"


def test_validate_fork_at_uuid_only_with_fork_from(tmp_path):
    config = _config(tmp_path)
    ok = argv_mod.validate(_start(tmp_path, fork_from=SID, fork_at=NEW.upper()), config, CATALOG)
    assert ok["fork_at"] == NEW and ok["fork_from"] == SID
    assert argv_mod.validate(_start(tmp_path, fork_from=SID, fork_at=None), config, CATALOG)[
        "fork_at"] is None
    assert refused(argv_mod.validate, _start(tmp_path, fork_from=SID, fork_at="nope"),
                   config, CATALOG) == "fork_at is not a UUID"
    assert refused(argv_mod.validate, _start(tmp_path, fork_at=NEW), config, CATALOG) == \
        "fork_at needs fork_from"


def test_validate_refuses_fork_with_resume_from(tmp_path):
    reason = refused(argv_mod.validate, _start(tmp_path, fork_from=SID, resume_from=NEW),
                     _config(tmp_path), CATALOG)
    assert reason == "fork_from cannot be combined with resume_from"


def test_validate_refuses_switch_to(tmp_path):
    config = _config(tmp_path)
    for value in (2, None):
        reason = refused(argv_mod.validate, _start(tmp_path, switch_to=value), config, CATALOG)
        assert "switch_to" in reason


def test_validate_handoff_args(tmp_path):
    from datetime import UTC, datetime
    config = _config(tmp_path)
    # Continue in panel: the hand-started pid and its start time
    ok = argv_mod.validate(_start(tmp_path, stop_external={
        "agent_pid": 4321, "agent_pid_start": "2026-12-01T09:00:00+00:00"}), config, CATALOG,
        resume=True)
    assert ok["stop_external"] == {"agent_pid": 4321,
                                   "agent_pid_start": datetime(2026, 12, 1, 9, tzinfo=UTC)}
    assert "stop_external" not in argv_mod.validate(_start(tmp_path), config, CATALOG)
    for bad in ("4321", {"agent_pid": "4321", "agent_pid_start": "2026-12-01T09:00:00+00:00"},
                {"agent_pid": 0, "agent_pid_start": "2026-12-01T09:00:00+00:00"},
                {"agent_pid": True, "agent_pid_start": "2026-12-01T09:00:00+00:00"},
                {"agent_pid": 4321, "agent_pid_start": "yesterday"},
                {"agent_pid": 4321, "agent_pid_start": "2026-12-01T09:00:00"},
                {"agent_pid": 4321}):
        refused(argv_mod.validate, _start(tmp_path, stop_external=bad), config, CATALOG,
                resume=True)
    # a start does not take it
    reason = refused(argv_mod.validate, _start(tmp_path, stop_external={
        "agent_pid": 4321, "agent_pid_start": "2026-12-01T09:00:00+00:00"}), config, CATALOG)
    assert "stop_external" in reason

    # Continue on the Mac: ids and a folder only
    good = {"agent": "claude", "agent_session_id": SID.upper(), "cwd": "/Users/owner/w"}
    assert argv_mod.validate_handoff(good) == {"agent": "claude", "agent_session_id": SID,
                                               "cwd": "/Users/owner/w", "account": None}
    assert argv_mod.validate_handoff({**good, "account": 2})["account"] == 2
    for bad in ({"agent_session_id": "x; rm -rf ~"}, {"agent_session_id": None},
                {"cwd": "relative/w"}, {"cwd": ""}, {"cwd": 3}, {"cwd": "/w\x00x"},
                {"account": "2"}, {"account": 0}, {"account": True}, {"agent": "gemini"}):
        refused(argv_mod.validate_handoff, {**good, **bad})
    refused(argv_mod.validate_handoff, "not a dict")


def test_validate_session_id_by_capability(tmp_path, monkeypatch):
    import dataclasses

    from wm_agent.adapters import registry
    claude = registry.AGENTS["claude"]
    picks = dataclasses.replace(
        claude, name="picks", modes=("ask", "full"),
        capabilities={**claude.capabilities, "chosen_session_id": False, "fork_at": False})
    monkeypatch.setitem(registry.AGENTS, "picks", picks)
    config = AgentConfig(roots=(tmp_path,), forbidden_modes=("full",))
    catalog = Models({"claude": {"opus": ()}, "picks": {"opus": ()}})
    start = _start(tmp_path, agent="picks", permission_mode="ask")
    del start["agent_session_id"]
    ok = argv_mod.validate(start, config, catalog)
    assert ok["agent_session_id"] is None and ok["agent"] == "picks"
    assert refused(argv_mod.validate, {**start, "agent_session_id": SID}, config, catalog) == \
        "agent_session_id is not taken"
    # a resume carries the id the agent named the session with, as the agent names ids
    assert argv_mod.validate({**start, "agent_session_id": "thread_01:ab"}, config, catalog,
                             resume=True)["agent_session_id"] == "thread_01:ab"
    assert argv_mod.validate(start, config, catalog, resume=True)["agent_session_id"] is None
    assert refused(argv_mod.validate, {**start, "agent_session_id": "-x"}, config, catalog,
                   resume=True) == "agent_session_id is not a session id"
    # the modes are the kind's, less the forbidden
    for mode in ("auto", "plan", "full"):
        assert refused(argv_mod.validate, {**start, "permission_mode": mode}, config,
                       catalog) == "bad_permission_mode"
    # the agent's own ids for resume and fork; never one that reads as a flag
    assert argv_mod.validate({**start, "resume_from": "thread_01:ab"}, config,
                             catalog)["resume_from"] == "thread_01:ab"
    assert argv_mod.validate({**start, "fork_from": "thread_01:ab"}, config,
                             catalog)["fork_from"] == "thread_01:ab"
    for bad in ("-x", "--help", "", "a b", 3):
        assert refused(argv_mod.validate, {**start, "resume_from": bad}, config,
                       catalog) == "resume_from is not a session id"
    assert refused(argv_mod.validate, {**start, "fork_from": "thread_01:ab", "fork_at": NEW},
                   config, catalog) == "fork_at is not taken"
    # the handoff takes the agent's own ids too
    assert argv_mod.validate_handoff({"agent": "picks", "agent_session_id": "thread_01:ab",
                                      "cwd": "/w"})["agent_session_id"] == "thread_01:ab"
    refused(argv_mod.validate_handoff, {"agent": "picks", "agent_session_id": "-x", "cwd": "/w"})
    # Claude names its sessions with UUIDs
    assert refused(argv_mod.validate, _start(tmp_path, resume_from="thread_01:ab"),
                   _config(tmp_path), CATALOG) == "resume_from is not a UUID"
    claude_start = _start(tmp_path)
    del claude_start["agent_session_id"]
    assert refused(argv_mod.validate, claude_start, _config(tmp_path), CATALOG) == \
        "agent_session_id is not a UUID"
