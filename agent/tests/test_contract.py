import copy
import hashlib
import json
import re

import pytest

from tests import contract

OBJECTS = ["status-v1.json", "watchdog-v1.json", "wm-status-v1.json",
           "wm-status-noplist-v1.json", "wm-status-unknown-v1.json", "wm-doctor-v1.json",
           "wm-ctl-v1.json", "wm-config-v1.json", "wm-config-set-v1.json", "wm-config-set-codex-homes-v1.json",
           "wm-config-set-custom-agents-v1.json",
           "wm-tools-v1.json",
           "wm-tools-prepare-v1.json", "wm-pair-v1.json", "wm-failure-v1.json",
           "wm-errors-v1.json", "wm-status-0.5-v1.json", "wm-tools-0.5-v1.json",
           "wm-tools-latest-v1.json", "wm-accounts-switch-v1.json", "wm-machine-rename-v1.json",
           "wm-agents-check-v1.json"]
LINES = ["wm-tools-run-v1.jsonl", "wm-join-v1.jsonl", "wm-join-denied-v1.jsonl"]
# gh's own answer, read only by the app: it has no "v".
FOREIGN = ["gh-release-view.json"]
LINE_KINDS = {"wm-tools-run-v1.jsonl": ("start", "line", "done"),
              "wm-join-v1.jsonl": ("request", "waiting", "done"),
              "wm-join-denied-v1.jsonl": ("request", "waiting", "done")}
# The answers of agent 0.5.0, kept byte for byte so the app keeps reading an older agent.
FROZEN = {
    "wm-status-0.5-v1.json": "c2c01095367d4139b4bf1bcf8f868bc775115d4beb4e817cb498a81d857d8ff9",
    "wm-tools-0.5-v1.json": "9bb1dc61ea199a43b41b6c4339a726b7bab6212e7ad19634cd78ac6a8c549d5f",
}


def test_the_contract_dir_holds_exactly_these_fixtures():
    assert sorted(p.name for p in contract.CONTRACT_DIR.iterdir()) == sorted(
        OBJECTS + LINES + FOREIGN)


@pytest.mark.parametrize("name", sorted(FROZEN))
def test_frozen_05_fixtures_are_byte_identical(name):
    data = (contract.CONTRACT_DIR / name).read_bytes()
    assert hashlib.sha256(data).hexdigest() == FROZEN[name]


def without(value: dict, *keys: str) -> dict:
    return {key: item for key, item in value.items() if key not in keys}


def test_the_06_status_only_adds_keys_to_the_05_one():
    now, then = contract.load("wm-status-v1.json"), contract.load("wm-status-0.5-v1.json")
    assert now["commands"] == ["accounts signin", "accounts switch", "agents check", "continue",
                               "install --launcher", "join", "machine rename", "tools latest"]
    added = ("program", "launcher", "launcher_ok")
    assert {name: without(job, *added) for name, job in now["jobs"].items()} == then["jobs"]
    # cswap's block moved from `accounts` to `cswap`; `accounts` is every agent's now
    agent = without(now["agent"], "launcher_pid", "handoffs", "agents", "accounts", "cswap")
    agent["keep_awake"] = without(agent["keep_awake"], "remote")
    assert agent == without(then["agent"], "accounts")
    assert now["agent"]["cswap"] == then["agent"]["accounts"]
    power = dict(now["power"])
    power["holders"] = [without(h, "named") for h in power["holders"]]
    assert without({**now, "power": power}, "commands", "launcher_off", "jobs", "agent") == without(
        then, "jobs", "agent")
    assert now["launcher_off"] is False
    assert "commands" not in then and "launcher_pid" not in then["agent"]
    assert now["agent"]["handoffs"] == [{"session_id": 40, "at": "2026-11-22T04:30:00Z"}]


def test_the_06_tools_only_add_keys_to_the_05_ones():
    now, then = contract.load("wm-tools-v1.json"), contract.load("wm-tools-0.5-v1.json")
    old_ids = [row["id"] for row in then["tools"]]
    # git turned optional after 0.5, and the CLI took the name `mooring`: the only values that
    # changed.
    renamed = json.loads(json.dumps(then["tools"]).replace('"tether tools ', '"mooring tools '))
    assert [without(row, "latest", "update", "group") for row in now["tools"]
            if row["id"] in old_ids] == [{**row, "required": False} if row["id"] == "git" else row
                                         for row in renamed]
    assert without(now, "latest_checked_at", "tools") == without(then, "tools")
    for row in now["tools"]:
        assert (row["latest"] is None) == (row["update"] is None), row["id"]
        assert row["update"] in (None, "available", "current", "unknown"), row["id"]


def test_tools_latest_answers_like_tools():
    latest = contract.load("wm-tools-latest-v1.json")
    contract.assert_shape(latest, contract.load("wm-tools-v1.json"))
    rows = {row["id"]: row for row in latest["tools"]}
    assert list(rows) == ["claude", "codex", "hermes", "agy", "opencode", "cswap", "tmux", "uv",
                          "git", "gh"]
    assert rows["gh"]["update"] == "available"
    gh_update = next(action for action in rows["gh"]["actions"] if action["id"] == "update")
    assert (gh_update["kind"], gh_update["runnable"], gh_update["display"]) == (
        "run", True, "brew upgrade gh")
    assert rows["git"]["update"] is None


def test_tools_sample_has_groups():
    groups = {"agent": ["claude", "codex", "hermes", "agy", "opencode"], "accounts": ["cswap"],
              "system": ["tmux"], "helper": ["uv", "git", "gh", "brew"]}
    for name in ("wm-tools-v1.json", "wm-tools-latest-v1.json"):
        rows = contract.load(name)["tools"]
        # The latest answer comes from a Mac with tmux and gh, where Homebrew is not listed.
        if name == "wm-tools-latest-v1.json":
            groups = {**groups, "helper": ["uv", "git", "gh"]}
        for group, ids in groups.items():
            assert [row["id"] for row in rows if row["group"] == group] == ids, (name, group)
        assert all(isinstance(row["group"], str) for row in rows)
    agents = [row for row in contract.load("wm-tools-v1.json")["tools"]
              if row["group"] == "agent"]
    assert [row["required"] for row in agents] == [True, False, False, False, False]
    assert not any("group" in row for row in contract.load("wm-tools-0.5-v1.json")["tools"])


def test_status_samples_have_agents_and_accounts():
    status = contract.load("status-v1.json")
    assert contract.load("wm-status-v1.json")["agent"] == status
    assert [row["agent"] for row in status["agents"]] == ["claude", "codex", "hermes"]
    assert set(status["agents"][0]) == {"agent", "version", "signed_in", "models",
                                        "min_version", "below_min"}
    assert all(isinstance(row["models"], int) and isinstance(row["below_min"], bool)
               for row in status["agents"])
    assert [(row["agent"], row["id"]) for row in status["accounts"]] == [("claude", 1),
                                                                        ("codex", 1)]
    for row in status["accounts"]:
        assert set(row) == {"agent", "id", "label", "active", "signed_in", "usage"}
        assert "token" not in str(row) and "key" not in str(row)
    assert set(status["cswap"]) == {"read_at", "active", "auto_running", "accounts"}


def test_doctor_sample_has_the_agent_fixes():
    checks = {check["id"]: check for check in contract.load("wm-doctor-v1.json")["checks"]}
    fixes = {check_id: check["fix"]["action"] for check_id, check in checks.items()
             if check["fix"] is not None and check["fix"]["kind"] == "action"}
    assert fixes["agent_version_hermes"] == "tool:hermes:update"
    assert fixes["signed_in_agy"] == "signin:agy:1"
    assert fixes["codex_signed_in"] == "signin:codex:2"
    assert checks["tool_opencode"]["ok"] is True and checks["tool_opencode"]["fix"] is None
    assert re.fullmatch(r"signin:[a-z][a-z0-9-]{0,31}:[1-9][0-9]*", fixes["signed_in_agy"])


def test_join_streams_end_with_one_done_line():
    approved = contract.load_lines("wm-join-v1.jsonl")
    denied = contract.load_lines("wm-join-denied-v1.jsonl")
    assert [line["t"] for line in approved] == ["request", "waiting", "waiting", "done"]
    assert [line["reachable"] for line in approved[1:3]] == [False, True]
    assert [line["t"] for line in denied] == ["request", "done"]
    for lines in (approved, denied):
        assert [line["t"] for line in lines].count("done") == 1
        assert re.fullmatch(r"[0-9A-Z]{4}-[0-9A-Z]{4}", lines[0]["fingerprint"])
        assert "token" not in lines[-1] and "secret" not in str(lines)
    assert approved[-1]["ok"] is True and approved[-1]["error"] is None
    assert (approved[-1]["machine_id"], approved[-1]["name"]) == (3, "MacBook")
    assert denied[-1]["ok"] is False and denied[-1]["error"]["code"] == "join_denied"
    contract.assert_shape(denied[-1], approved[-1])
    contract.assert_shape(denied[-1]["error"], contract.load("wm-failure-v1.json")["error"])


def test_the_gh_release_answer_names_both_assets():
    release = contract.load("gh-release-view.json")
    assert (release["tagName"], release["isDraft"], release["isPrerelease"]) == (
        "v0.6.1", False, False)
    assert [(a["name"], a["size"]) for a in release["assets"]] == [
        ("Mooring-0.6.1.dmg", 9123456), ("Mooring-0.6.1.dmg.sha256", 83)]


@pytest.mark.parametrize("name", OBJECTS)
def test_assert_shape_accepts_each_fixture_against_itself(name):
    fixture = contract.load(name)
    contract.assert_shape(copy.deepcopy(fixture), fixture)


def test_assert_shape_accepts_each_line_against_itself():
    lines = contract.load_lines("wm-tools-run-v1.jsonl")
    assert [line["t"] for line in lines] == ["start", "line", "line", "done"]
    for line in lines:
        contract.assert_shape(copy.deepcopy(line), line)
    contract.assert_shape(lines[-1]["tool"], contract.load("wm-tools-v1.json")["tools"][0])


def test_join_lines_of_one_kind_share_one_shape():
    lines = contract.load_lines("wm-join-v1.jsonl") + contract.load_lines("wm-join-denied-v1.jsonl")
    first = {}
    for line in lines:
        contract.assert_shape(line, first.setdefault(line["t"], line))


def test_the_status_answer_nests_both_state_files():
    status = contract.load("wm-status-v1.json")
    assert status["agent"] == contract.load("status-v1.json")
    assert status["watchdog"] == contract.load("watchdog-v1.json")


def test_the_noplist_status_is_the_healthy_one_with_the_watchdog_plist_gone():
    healthy = contract.load("wm-status-v1.json")
    noplist = contract.load("wm-status-noplist-v1.json")
    contract.assert_shape(noplist, healthy)
    assert (healthy["jobs"]["watchdog"]["plist"],
            healthy["jobs"]["watchdog"]["plist_current"]) == (True, True)
    assert noplist["jobs"]["watchdog"] == {**healthy["jobs"]["watchdog"], "plist": False,
                                           "plist_current": None, "program": None,
                                           "launcher": None, "launcher_ok": None}
    noplist["jobs"]["watchdog"] = healthy["jobs"]["watchdog"]
    assert noplist == healthy


def test_the_unknown_status_is_the_healthy_one_with_launchd_unanswered():
    healthy = contract.load("wm-status-v1.json")
    unknown = contract.load("wm-status-unknown-v1.json")
    contract.assert_shape(unknown, healthy)
    unanswered = {"loaded": None, "running": None, "pid": None, "enabled": None}
    for name, job in healthy["jobs"].items():
        assert unknown["jobs"][name] == {**job, **unanswered}
    unknown["jobs"] = healthy["jobs"]
    assert unknown == healthy


def test_assert_shape_rejects_a_missing_or_an_extra_key():
    fixture = contract.load("status-v1.json")
    missing = copy.deepcopy(fixture)
    del missing["core"]["reason"]
    with pytest.raises(AssertionError, match=r"\$\.core: missing \['reason'\], extra \[\]"):
        contract.assert_shape(missing, fixture)
    extra = copy.deepcopy(fixture)
    extra["sessions"][1]["title"] = "secret work"
    with pytest.raises(AssertionError, match=r"\$\.sessions\[1\]: missing \[\], extra"):
        contract.assert_shape(extra, fixture)


def test_assert_shape_rejects_a_type_change():
    fixture = contract.load("status-v1.json")
    for path, value in ((("pid",), "4321"), (("sessions_live",), True),
                        (("panel", "open"), 1), (("roots",), "/Users/owner"),
                        (("cswap", "accounts"), {}), (("accounts",), {}),
                        (("agents",), "claude"), (("roots",), [3])):
        changed = copy.deepcopy(fixture)
        target = changed
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        with pytest.raises(AssertionError):
            contract.assert_shape(changed, fixture)
    loose = copy.deepcopy(fixture)
    loose["machine_name"], loose["cswap"], loose["core"]["reason"] = None, None, "refused"
    loose["sessions"], loose["pid"] = [], 4321.0
    contract.assert_shape(loose, fixture)


@pytest.mark.parametrize("name", OBJECTS)
def test_every_fixture_is_version_1(name):
    text = (contract.CONTRACT_DIR / name).read_text()
    assert re.match(r'\{\s*"v": 1,', text), f"{name} does not start with \"v\": 1"
    assert contract.load(name)["v"] == 1


@pytest.mark.parametrize("name", LINES)
def test_every_line_carries_its_kind(name):
    for line in contract.load_lines(name):
        assert next(iter(line)) == "t"
        assert line["t"] in LINE_KINDS[name]


def strings(value):
    if isinstance(value, dict):
        for key, item in value.items():
            yield key
            yield from strings(item)
    elif isinstance(value, list):
        for item in value:
            yield from strings(item)
    elif isinstance(value, str):
        yield value


@pytest.mark.parametrize("name", OBJECTS + LINES + FOREIGN)
def test_fixtures_hold_neutral_values_only(name):
    text = (contract.CONTRACT_DIR / name).read_text()
    data = contract.load_lines(name) if name.endswith(".jsonl") else contract.load(name)
    for value in strings(data):
        for user in re.findall(r"/Users/([^/\s\"']+)", value):
            assert user == "owner", f"{name}: {value}"
        for domain in re.findall(r"[\w.+-]+@([\w-]+(?:\.[\w-]+)+)", value):
            assert domain == "example.com", f"{name}: {value}"
    assert not re.search(r"[0-9a-fA-F]{32,}", text), name


def test_the_first_doctor_check_pins_the_fix_shape():
    first = contract.load("wm-doctor-v1.json")["checks"][0]
    assert first["ok"] is False
    assert set(first["fix"]) == {"kind", "action", "label", "text"}
    assert all(value is not None for key, value in first["fix"].items() if key != "text")
    contract.assert_shape({"kind": "info", "action": None, "label": None, "text": "t"},
                          first["fix"])
    with pytest.raises(AssertionError):
        contract.assert_shape({"kind": "action", "action": "restart"}, first["fix"])


def first_non_null(items, key):
    return next((item[key] for item in items if item[key] is not None), None)


def test_every_open_type_has_a_non_null_example():
    tools = contract.load("wm-tools-v1.json")["tools"]
    actions = [action for tool in tools for action in tool["actions"]]
    assert isinstance(first_non_null(actions, "downloads"), str)
    assert isinstance(first_non_null(actions, "unavailable"), str)
    done = contract.load_lines("wm-tools-run-v1.jsonl")[-1]
    assert done["error"] is not None
    contract.assert_shape(done["error"], contract.load("wm-failure-v1.json")["error"])
    assert isinstance(first_non_null(done["tool"]["actions"], "downloads"), str)
    account = contract.load("status-v1.json")["cswap"]["accounts"][0]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", account["login_expires_at"])
    assert isinstance(first_non_null(contract.load("status-v1.json")["agents"], "min_version"),
                      str)
    rows = contract.load("wm-tools-v1.json")["tools"]
    latest = [row["latest"] for row in rows if row["latest"] is not None]
    assert isinstance(first_non_null(latest, "version"), str)
    failed = first_non_null(latest, "error")
    contract.assert_shape(failed, contract.load("wm-failure-v1.json")["error"])
    assert failed["code"] == "latest_failed"
    assert {row["update"] for row in rows} == {None, "available", "current", "unknown"}
    job = contract.load("wm-status-v1.json")["jobs"]["agent"]
    assert (job["program"], job["launcher_ok"]) == ("launcher", True)
    assert job["launcher"].endswith(".app/Contents/MacOS/agent-launcher")


def test_the_config_answer_has_the_api_key_switch_and_no_models():
    config = contract.load("wm-config-v1.json")["config"]
    assert "models" not in config
    assert config["claude_api_key"] is False


def test_the_config_answer_lists_the_codex_homes():
    assert contract.load("wm-config-v1.json")["config"]["codex_homes"] == ["/Users/owner/.codex"]
