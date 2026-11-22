import copy
import re

import pytest

from tests import contract

OBJECTS = ["status-v1.json", "watchdog-v1.json", "wm-status-v1.json",
           "wm-status-noplist-v1.json", "wm-status-unknown-v1.json", "wm-doctor-v1.json",
           "wm-ctl-v1.json", "wm-config-v1.json", "wm-config-set-v1.json", "wm-tools-v1.json",
           "wm-tools-prepare-v1.json", "wm-pair-v1.json", "wm-failure-v1.json",
           "wm-errors-v1.json"]
LINES = ["wm-tools-run-v1.jsonl"]


def test_the_contract_dir_holds_exactly_these_fixtures():
    assert sorted(p.name for p in contract.CONTRACT_DIR.iterdir()) == sorted(OBJECTS + LINES)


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
                                           "plist_current": None}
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
                        (("accounts", "accounts"), {}), (("roots",), [3])):
        changed = copy.deepcopy(fixture)
        target = changed
        for key in path[:-1]:
            target = target[key]
        target[path[-1]] = value
        with pytest.raises(AssertionError):
            contract.assert_shape(changed, fixture)
    loose = copy.deepcopy(fixture)
    loose["machine_name"], loose["accounts"], loose["core"]["reason"] = None, None, "refused"
    loose["sessions"], loose["pid"] = [], 4321.0
    contract.assert_shape(loose, fixture)


@pytest.mark.parametrize("name", OBJECTS)
def test_every_fixture_is_version_1(name):
    text = (contract.CONTRACT_DIR / name).read_text()
    assert re.match(r'\{\s*"v": 1,', text), f"{name} does not start with \"v\": 1"
    assert contract.load(name)["v"] == 1


def test_every_line_carries_its_kind():
    for line in contract.load_lines("wm-tools-run-v1.jsonl"):
        assert next(iter(line)) == "t"
        assert line["t"] in ("start", "line", "done")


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


@pytest.mark.parametrize("name", OBJECTS + LINES)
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
    account = contract.load("status-v1.json")["accounts"]["accounts"][0]
    assert re.fullmatch(r"\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ", account["login_expires_at"])
