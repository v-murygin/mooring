"""`wm config get|set`: one key at a time, checked, written 0600 and atomically, a hand edit
backed up first."""
import json
import stat
import tomllib
from pathlib import Path

import pytest

from tests import contract
from wm_agent import config_cli, install
from wm_agent.config import dump_toml, load_config
from wm_agent.paths import config_dir, config_path

KEEP_AWAKE_KEYS = ("keep_awake.when", "keep_awake.power", "keep_awake.display")


def run(capsys, *argv):
    code = config_cli.main(list(argv))
    out = capsys.readouterr().out
    return code, (json.loads(out) if "--json" in argv else out)


def write_config(text):
    config_dir().mkdir(parents=True, exist_ok=True)
    config_path().write_text(text)


def folder(agent_env, name):
    path = agent_env.home / name
    path.mkdir(parents=True)
    return path


def test_get_without_a_file_gives_defaults_and_the_home_root(agent_env, capsys):
    code, answer = run(capsys, "get", "--json")
    assert code == 0
    assert answer == {"v": 1, "ok": True, "path": str(config_path()), "exists": False,
                      "config": {"roots": [], "roots_effective": [str(agent_env.home)],
                                 "forbidden_modes": [], "claude_api_key": False,
                                 "codex_homes": [str(agent_env.home / ".codex")],
                                 "disabled_agents": [], "custom_agents": [],
                                 "skipped_agents": [],
                                 "keep_awake": {"when": "sessions", "power": "ac",
                                                "display": "allow", "lid": "off",
                                                "battery_floor": "20"}}}
    assert not config_path().exists()


def test_get_shows_an_empty_codex_homes_as_written(agent_env, capsys):
    write_config("codex_homes = []\n")
    assert run(capsys, "get", "--json")[1]["config"]["codex_homes"] == []


def test_get_reads_the_file(agent_env, capsys):
    write_config('roots = ["~/code"]\nclaude_api_key = true\n\n[keep_awake]\nwhen = "always"\n')
    code, answer = run(capsys, "get", "--json")
    assert code == 0 and answer["exists"] is True
    assert answer["config"] == {"roots": [str(agent_env.home / "code")],
                                "roots_effective": [str(agent_env.home / "code")],
                                "forbidden_modes": [], "claude_api_key": True,
                                "codex_homes": [str(agent_env.home / ".codex")],
                                "disabled_agents": [], "custom_agents": [],
                                "skipped_agents": [],
                                "keep_awake": {"when": "always", "power": "ac",
                                               "display": "allow", "lid": "off",
                                               "battery_floor": "20"}}


def test_get_in_human_form(agent_env, capsys):
    code, out = run(capsys, "get")
    assert code == 0
    assert str(config_path()) in out and str(agent_env.home) in out and "sessions" in out


def test_set_claude_api_key_applies_restart(agent_env, capsys):
    code, answer = run(capsys, "set", "claude_api_key", "true", "--json")
    assert code == 0
    assert answer == {"v": 1, "ok": True, "key": "claude_api_key", "value": True,
                      "applies": "restart", "warnings": []}
    assert tomllib.loads(config_path().read_text()) == {"claude_api_key": True}
    assert load_config().claude_api_key is True
    assert run(capsys, "set", "claude_api_key", "false", "--json")[0] == 0
    assert load_config().claude_api_key is False
    for bad in ('"true"', "1", "yes"):
        code, answer = run(capsys, "set", "claude_api_key", bad, "--json")
        assert code == 1 and answer["error"]["code"] == "bad_value"
        assert "claude_api_key" in answer["error"]["message"]


def test_set_roots_applies_restart(agent_env, capsys):
    dev = folder(agent_env, "Development")
    code, answer = run(capsys, "set", "roots", '["~/Development"]', "--json")
    assert code == 0
    assert answer == {"v": 1, "ok": True, "key": "roots", "value": [str(dev)],
                      "applies": "restart", "warnings": []}
    assert tomllib.loads(config_path().read_text()) == {"roots": [str(dev)]}
    assert load_config().roots == (dev,)


def test_set_roots_to_none_means_the_home_folder(agent_env, capsys):
    write_config('roots = ["/tmp"]\n')
    code, answer = run(capsys, "set", "roots", "[]", "--json")
    assert code == 0 and answer["value"] == []
    assert load_config().roots == (agent_env.home,)


def _unreadable(agent_env):
    path = folder(agent_env, "locked")
    path.chmod(0)
    return [str(path)], f"{path} is not readable"


@pytest.mark.parametrize("case", ["relative", "not a folder", "a file", "unreadable", "root",
                                  "21 roots", "not a list"])
def test_set_roots_bad_values(agent_env, capsys, case):
    good = folder(agent_env, "good")
    (agent_env.home / "file.txt").write_text("x")
    value, reason = {
        "relative": (["code"], "code is not an absolute path"),
        "not a folder": ([str(agent_env.home / "nope")],
                         f"{agent_env.home / 'nope'} is not a folder"),
        "a file": (["~/file.txt"], "~/file.txt is not a folder"),
        "unreadable": None,
        "root": ([str(good), "/"], "/ cannot be a root"),
        "21 roots": ([str(good)] * 21, "more than 20 roots"),
        "not a list": ("~/good", "must be a list of absolute paths"),
    }[case] or _unreadable(agent_env)
    write_config('roots = ["/tmp"]\n')
    before = config_path().read_text()
    try:
        code, answer = run(capsys, "set", "roots", json.dumps(value), "--json")
    finally:
        for child in agent_env.home.iterdir():
            child.chmod(0o755)
    assert code == 1
    assert answer == {"v": 1, "ok": False,
                      "error": {"code": "bad_value", "message": f"roots: {reason}"}}
    assert config_path().read_text() == before


def test_twenty_roots_are_allowed(agent_env, capsys):
    good = folder(agent_env, "good")
    code, answer = run(capsys, "set", "roots", json.dumps([str(good)] * 20), "--json")
    assert code == 0 and len(answer["value"]) == 20


@pytest.mark.parametrize(("key", "value", "reason"), [
    ("keep_awake.when", "off", None), ("keep_awake.when", "always", None),
    ("keep_awake.when", "sometimes", "must be off, sessions or always"),
    ("keep_awake.power", "any", None), ("keep_awake.power", "battery", "must be ac or any"),
    ("keep_awake.display", "on", None), ("keep_awake.display", True, "must be allow or on"),
])
def test_set_keep_awake_keys_apply_live(agent_env, capsys, key, value, reason):
    code, answer = run(capsys, "set", key, json.dumps(value), "--json")
    if reason is None:
        assert code == 0
        assert answer == {"v": 1, "ok": True, "key": key, "value": value, "applies": "live",
                          "warnings": []}
        assert getattr(load_config().keep_awake, key.split(".")[1]) == value
    else:
        assert code == 1
        assert answer["error"] == {"code": "bad_value", "message": f"{key}: {reason}"}
        assert not config_path().exists()


def test_a_bare_word_is_the_word_for_a_keep_awake_key(agent_env, capsys):
    code, answer = run(capsys, "set", "keep_awake.when", "off", "--json")
    assert code == 0 and answer["value"] == "off"
    assert load_config().keep_awake.when == "off"
    code, answer = run(capsys, "set", "keep_awake.when", "sometimes", "--json")
    assert code == 1
    assert answer["error"] == {"code": "bad_value",
                               "message": "keep_awake.when: must be off, sessions or always"}


def test_roots_that_are_not_json_are_a_bad_value(agent_env, capsys):
    folder(agent_env, "good")
    code, answer = run(capsys, "set", "roots", "~/good", "--json")
    assert code == 1
    assert answer["error"] == {"code": "bad_value",
                               "message": "roots: must be a list of absolute paths"}


@pytest.mark.parametrize("root", ["//", "/./", "link to /"])
def test_every_spelling_of_the_disk_root_is_refused(agent_env, capsys, root):
    if root == "link to /":
        (agent_env.home / "rootlink").symlink_to("/")
        root = str(agent_env.home / "rootlink")
    code, answer = run(capsys, "set", "roots", json.dumps([root]), "--json")
    assert code == 1
    assert answer["error"] == {"code": "bad_value", "message": "roots: / cannot be a root"}
    assert not config_path().exists()


def test_two_backups_in_one_second_keep_both_hand_edits(agent_env, capsys, monkeypatch):
    monkeypatch.setattr(config_cli.time, "time", lambda: 1_795_000_000.0)
    write_config('# first\nroots = ["/tmp"]\n')
    assert run(capsys, "set", "keep_awake.when", '"off"', "--json")[0] == 0
    write_config('# second\nroots = ["/tmp"]\n')
    assert run(capsys, "set", "keep_awake.when", '"always"', "--json")[0] == 0
    stamp = "config.toml.wm-backup-20261118T110640Z"
    assert (config_dir() / stamp).read_text().startswith("# first")
    assert (config_dir() / f"{stamp}-2").read_text().startswith("# second")


def test_setting_one_key_keeps_the_others(agent_env, capsys):
    dev = folder(agent_env, "dev")
    write_config(dump_toml({"roots": [str(dev)], "claude_api_key": True,
                            "keep_awake": {"when": "always"}}))
    assert run(capsys, "set", "keep_awake.display", '"on"', "--json")[0] == 0
    assert tomllib.loads(config_path().read_text()) == {
        "roots": [str(dev)], "claude_api_key": True,
        "keep_awake": {"when": "always", "display": "on"}}


def test_unknown_key_is_bad_key(agent_env, capsys):
    code, answer = run(capsys, "set", "models", '["opus"]', "--json")
    assert code == 1
    assert answer["error"] == {
        "code": "bad_key",
        "message": "Unknown setting models; known: roots, codex_homes, claude_api_key, "
                   "disabled_agents, custom_agents, keep_awake.when, keep_awake.power, "
                   "keep_awake.display, keep_awake.lid, keep_awake.battery_floor"}
    assert not config_path().exists()


@pytest.mark.parametrize(("text", "key"), [
    ('roots = []\nextra = 1\n', "extra"),
    ('models = ["opus"]\n', "models"),
    ('[keep_awake]\nwhen = "off"\nlinger = 5\n', "keep_awake.linger"),
])
def test_file_with_an_unmanaged_key_is_refused(agent_env, capsys, text, key):
    write_config(text)
    code, answer = run(capsys, "set", "keep_awake.when", '"always"', "--json")
    assert code == 1
    assert answer["error"] == {
        "code": "config_unknown_key",
        "message": f"config.toml has a key mooring does not manage: {key}; edit the file by hand"}
    assert config_path().read_text() == text
    assert sorted(p.name for p in config_dir().iterdir()) == ["config.toml"]


def test_unreadable_toml_changes_nothing(agent_env, capsys):
    write_config("roots = [\n")
    code, answer = run(capsys, "set", "keep_awake.when", '"off"', "--json")
    assert code == 1 and answer["error"]["code"] == "config_unreadable"
    message = answer["error"]["message"]
    assert message.startswith("config.toml is not valid TOML (")
    assert message.endswith("); nothing was changed")
    assert config_path().read_text() == "roots = [\n"
    assert sorted(p.name for p in config_dir().iterdir()) == ["config.toml"]
    code, answer = run(capsys, "get", "--json")
    assert code == 1 and answer["error"]["code"] == "config_unreadable"


def test_hand_edited_file_is_backed_up_before_the_write(agent_env, capsys, monkeypatch):
    monkeypatch.setattr(config_cli.time, "time", lambda: 1_795_000_000.0)
    hand = '# my roots\nroots = ["/tmp"]\n'
    write_config(hand)
    assert run(capsys, "set", "keep_awake.when", '"off"', "--json")[0] == 0
    backup = config_dir() / "config.toml.wm-backup-20261118T110640Z"
    assert backup.read_text() == hand
    assert stat.S_IMODE(backup.stat().st_mode) == 0o600
    assert config_path().read_text() == 'roots = ["/tmp"]\n\n[keep_awake]\nwhen = "off"\n'

    monkeypatch.setattr(config_cli.time, "time", lambda: 1_795_000_100.0)
    assert run(capsys, "set", "keep_awake.power", '"any"', "--json")[0] == 0
    assert sorted(p.name for p in config_dir().iterdir()) == [
        "config.toml", "config.toml.wm-backup-20261118T110640Z"]     # its own text: no backup


def test_written_file_0600_in_a_0700_dir_and_round_trips(agent_env, capsys):
    weird = folder(agent_env, 'a "quoted" \\ dir\tx')
    assert run(capsys, "set", "roots", json.dumps([str(weird)]), "--json")[0] == 0
    assert run(capsys, "set", "keep_awake.when", '"always"', "--json")[0] == 0
    assert stat.S_IMODE(config_path().stat().st_mode) == 0o600
    assert stat.S_IMODE(config_dir().stat().st_mode) == 0o700
    text = config_path().read_text()
    assert tomllib.loads(text) == {"roots": [str(weird)], "keep_awake": {"when": "always"}}
    assert dump_toml(tomllib.loads(text)) == text
    assert sorted(p.name for p in config_dir().iterdir()) == ["config.toml"]
    assert load_config().roots == (weird,)


def test_dump_toml_round_trips_every_managed_shape():
    data = {"roots": ["/a b", "/ü/\u007f/\x01", 'q"\\'], "forbidden_modes": ["x"], "claude_api_key": False,
            "keep_awake": {"when": "off", "power": "any", "display": "on"}}
    text = dump_toml(data)
    assert tomllib.loads(text) == data
    assert dump_toml({}) == ""


def protected_note(who: str) -> str:
    return ("Folders inside Desktop, Documents, Downloads, iCloud Drive or external disks are "
            "protected by macOS. The agent may be refused there, or macOS asks once whether "
            f"{who} may access the folder; prefer folders outside them, such as ~/Development.")


def test_protected_folder_warning(agent_env, capsys):
    code_dir = folder(agent_env, "Documents/code")
    plain = folder(agent_env, "Development")
    code, answer = run(capsys, "set", "roots", json.dumps([str(plain), str(code_dir)]), "--json")
    assert code == 0 and answer["warnings"] == [protected_note("Python")]
    code, answer = run(capsys, "set", "roots", json.dumps([str(plain)]), "--json")
    assert answer["warnings"] == []
    icloud = folder(agent_env, "Library/Mobile Documents/com~apple~CloudDocs/x")
    assert run(capsys, "set", "roots", json.dumps([str(icloud)]), "--json")[1]["warnings"] == [
        protected_note("Python")]


@pytest.mark.parametrize(("launcher", "who"), [
    ("/Applications/Mooring.app/Contents/MacOS/agent-launcher", "Mooring"),
    (None, "Python"),
])
def test_roots_warning_names_mooring_or_python_by_shape(agent_env, capsys, launcher, who):
    argv = install.job_argv(install.AGENT_LABEL, "/x/mooring", launcher and Path(launcher))
    plist = install.plist_path(install.AGENT_LABEL)
    plist.parent.mkdir(parents=True)
    plist.write_bytes(install.render_plist(install.AGENT_LABEL, argv, "/usr/bin"))
    code_dir = folder(agent_env, "Documents/code")
    code, answer = run(capsys, "set", "roots", json.dumps([str(code_dir)]), "--json")
    assert code == 0 and answer["warnings"] == [protected_note(who)]


def test_set_in_human_form(agent_env, capsys):
    folder(agent_env, "Documents")
    code, out = run(capsys, "set", "roots", '["~/Documents"]')
    assert code == 0 and "Restart the agent" in out and protected_note("Python") in out
    assert config_cli.main(["set", "keep_awake.when", '"nope"']) == 1
    captured = capsys.readouterr()
    assert captured.out == ""
    assert "keep_awake.when: must be off, sessions or always" in captured.err


@pytest.mark.parametrize("argv", [[], ["get", "roots"], ["set", "roots"], ["wipe"]])
def test_usage_errors_exit_2(argv):
    with pytest.raises(SystemExit) as raised:
        config_cli.main(argv)
    assert raised.value.code == 2


def test_answers_match_the_contract(agent_env, capsys):
    contract.assert_shape(run(capsys, "get", "--json")[1], contract.load("wm-config-v1.json"))
    folder(agent_env, "Documents/code")
    answer = run(capsys, "set", "roots", '["~/Documents/code"]', "--json")[1]
    contract.assert_shape(answer, contract.load("wm-config-set-v1.json"))
    fixture = contract.load("wm-config-set-v1.json")
    for key in KEEP_AWAKE_KEYS:
        value = {"keep_awake.when": "off", "keep_awake.power": "any",
                 "keep_awake.display": "on"}[key]
        answer = run(capsys, "set", key, json.dumps(value), "--json")[1]
        assert answer.keys() == fixture.keys()
        assert answer["value"] == value and answer["applies"] == "live"
    homes = run(capsys, "set", "codex_homes", '["~/.codex", "~/.codex-work"]', "--json")[1]
    contract.assert_shape(homes, contract.load("wm-config-set-codex-homes-v1.json"))
    contract.assert_shape(run(capsys, "set", "roots", "1", "--json")[1],
                          contract.load("wm-failure-v1.json"))


def test_machine_shell_survives_a_write(agent_env, capsys):
    dev = folder(agent_env, "dev")
    write_config("machine_shell = false\n")
    assert run(capsys, "set", "roots", json.dumps([str(dev)]), "--json")[0] == 0
    assert tomllib.loads(config_path().read_text()) == {"roots": [str(dev)],
                                                        "machine_shell": False}
    write_config('machine_shell = "no"\n')
    code, answer = run(capsys, "set", "roots", json.dumps([str(dev)]), "--json")
    assert code == 1
    assert answer["error"] == {"code": "bad_value",
                               "message": "machine_shell: must be true or false"}
    assert config_path().read_text() == 'machine_shell = "no"\n'


def test_set_codex_homes_applies_restart(agent_env, capsys):
    code, answer = run(capsys, "set", "codex_homes", '["~/.codex", "/srv/codex-2"]', "--json")
    assert code == 0
    assert answer == {"v": 1, "ok": True, "key": "codex_homes",
                      "value": [str(agent_env.home / ".codex"), "/srv/codex-2"],
                      "applies": "restart", "warnings": []}
    assert tomllib.loads(config_path().read_text()) == {
        "codex_homes": [str(agent_env.home / ".codex"), "/srv/codex-2"]}
    assert load_config().codex_homes == (agent_env.home / ".codex", Path("/srv/codex-2"))


def test_set_codex_homes_keeps_the_other_keys(agent_env, capsys):
    dev = folder(agent_env, "dev")
    write_config(f'roots = ["{dev}"]\n')
    assert run(capsys, "set", "codex_homes", '["/srv/codex"]', "--json")[0] == 0
    assert tomllib.loads(config_path().read_text()) == {"roots": [str(dev)],
                                                        "codex_homes": ["/srv/codex"]}


@pytest.mark.parametrize("case", ["relative", "empty", "twice", "alias", "not a list",
                                  "not strings"])
def test_set_codex_homes_bad_values(agent_env, capsys, case):
    real = folder(agent_env, "real")
    (agent_env.home / "alias").symlink_to(real)
    value, reason = {
        "relative": (["codex"], "codex is not an absolute path"),
        "empty": ([], "must list at least one folder"),
        "twice": (["/srv/a", "/srv/a"], "/srv/a is listed twice"),
        "alias": ([str(real), "~/alias"], "~/alias is listed twice"),
        "not a list": ("/srv/a", "must be a list of absolute paths"),
        "not strings": ([1], "must be a list of absolute paths"),
    }[case]
    write_config('codex_homes = ["/srv/old"]\n')
    before = config_path().read_text()
    code, answer = run(capsys, "set", "codex_homes", json.dumps(value), "--json")
    assert code == 1
    assert answer == {"v": 1, "ok": False,
                      "error": {"code": "bad_value", "message": f"codex_homes: {reason}"}}
    assert config_path().read_text() == before


def test_codex_homes_survive_a_write(agent_env, capsys):
    dev = folder(agent_env, "dev")
    write_config('codex_homes = ["~/.codex", "/srv/codex-2"]\n')
    assert run(capsys, "get", "--json")[1]["config"]["codex_homes"] == [
        str(agent_env.home / ".codex"), "/srv/codex-2"]
    assert run(capsys, "set", "roots", json.dumps([str(dev)]), "--json")[0] == 0
    assert tomllib.loads(config_path().read_text()) == {
        "roots": [str(dev)], "codex_homes": ["~/.codex", "/srv/codex-2"]}
    write_config('codex_homes = "~/.codex"\n')
    code, answer = run(capsys, "set", "roots", json.dumps([str(dev)]), "--json")
    assert code == 1
    assert answer["error"] == {"code": "bad_value",
                               "message": "codex_homes: must be a list of strings"}


GOOSE = {"name": "goose", "label": "Goose", "command": "/opt/homebrew/bin/goose",
         "args": ["acp"], "env": {"GOOSE_PROVIDER": "anthropic"}}


def test_disabled_agents_applies_live_and_never_takes_claude(agent_env, capsys):
    code, answer = run(capsys, "set", "disabled_agents", '["hermes", "goose"]', "--json")
    assert code == 0 and answer["value"] == ["hermes", "goose"] and answer["applies"] == "live"
    assert tomllib.loads(config_path().read_text())["disabled_agents"] == ["hermes", "goose"]
    code, answer = run(capsys, "set", "disabled_agents", '["claude"]', "--json")
    assert code == 1 and answer["error"]["code"] == "bad_value"
    assert "Claude cannot be turned off" in answer["error"]["message"]
    assert run(capsys, "set", "disabled_agents", '["Not An Id"]', "--json")[0] == 1
    assert run(capsys, "set", "disabled_agents", '"hermes"', "--json")[0] == 1


def test_custom_agents_write_inline_tables_and_answer_names_only(agent_env, capsys):
    code, answer = run(capsys, "set", "custom_agents", json.dumps([GOOSE]), "--json")
    assert code == 0 and answer["applies"] == "restart"
    # the answer never carries an env value
    assert answer["value"] == ["goose"]
    contract.assert_shape(answer, contract.load("wm-config-set-custom-agents-v1.json"))
    assert tomllib.loads(config_path().read_text())["custom_agents"] == [GOOSE]
    config = run(capsys, "get", "--json")[1]["config"]
    assert config["custom_agents"] == [GOOSE] and config["skipped_agents"] == []
    contract.assert_shape(run(capsys, "get", "--json")[1], contract.load("wm-config-v1.json"))


@pytest.mark.parametrize("bad, reason", [
    ([{**GOOSE, "name": "codex"}], "taken"),
    ([GOOSE, GOOSE], "taken"),
    ([{**GOOSE, "name": "Goose"}], "lowercase"),
    ([{**GOOSE, "command": " "}], "command is required"),
    ([{**GOOSE, "args": "acp"}], "args"),
    ([{**GOOSE, "env": {"1BAD": "x"}}], "env"),
    ([{**GOOSE, "extra": 1}], "unknown key"),
])
def test_custom_agents_refuse_a_bad_entry(agent_env, capsys, bad, reason):
    code, answer = run(capsys, "set", "custom_agents", json.dumps(bad), "--json")
    assert code == 1 and answer["error"]["code"] == "bad_value" and reason in answer["error"]["message"]
    assert not config_path().exists()


def test_a_bad_custom_agent_in_the_file_is_skipped_not_fatal(agent_env, capsys):
    write_config('custom_agents = [\n  {name = "goose", command = "goose"},\n'
                 '  {name = "codex", command = "x"},\n  {command = "y"},\n]\n'
                 'disabled_agents = ["claude", "hermes"]\n')
    config = load_config()
    assert [agent.name for agent in config.custom_agents] == ["goose"]
    assert [name for name, _ in config.skipped_agents] == ["codex", "#3"]
    assert config.disabled_agents == ("hermes",)
    assert run(capsys, "get", "--json")[1]["config"]["skipped_agents"][0]["name"] == "codex"
