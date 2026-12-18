"""A machine's new name reaches this Mac's status: the assembled agent against a real core,
renamed by `mooring machine rename` or by the owner in the real panel, read back through
`status.json` and `mooring status --json`."""
import json
import time

from tests import contract
from tests.integration.conftest import IT_TIMINGS
from wm_agent import cli, paths, statefile

# The name arrives with a heartbeat answer; whoami is read again only every 10 minutes.
ONE_BEAT = IT_TIMINGS.heartbeat + 1.5


def wait_for(predicate, timeout: float, what: str):
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"{what}: not within {timeout} s")
        time.sleep(0.05)


def status_name() -> str | None:
    status = statefile.read_json(paths.status_path())
    return status["machine_name"] if status else None


def wm_json(capsys, *argv: str) -> tuple[int, dict]:
    code = cli.main([*argv, "--json"])
    return code, json.loads(capsys.readouterr().out)


def test_machine_rename_reaches_status_json_within_one_beat(owner, paired, agent, capsys):
    agent()
    wait_for(lambda: status_name() == "it-mac", 20, "the first name in status.json")

    code, answer = wm_json(capsys, "machine", "rename", "  Studio Mac  ")
    renamed_at = time.monotonic()
    assert code == 0
    contract.assert_shape(answer, contract.load("wm-machine-rename-v1.json"))
    assert answer == {"v": 1, "ok": True, "machine_id": paired.machine_id, "name": "Studio Mac"}

    wait_for(lambda: status_name() == "Studio Mac", ONE_BEAT, "the new name in status.json")
    assert time.monotonic() - renamed_at <= ONE_BEAT
    _, status = wm_json(capsys, "status")
    assert status["agent"]["machine_name"] == "Studio Mac"
    [machine] = [m for m in owner.get("/api/machines")["machines"]
                 if m["id"] == paired.machine_id]
    assert machine["name"] == "Studio Mac"


def test_machine_rename_to_a_taken_name_changes_nothing(owner, paired, agent, capsys):
    owner.post("/api/machines", {"name": "Other Mac"})
    agent()
    wait_for(lambda: status_name() == "it-mac", 20, "the first name in status.json")

    code, answer = wm_json(capsys, "machine", "rename", "Other Mac")
    assert code == 1
    assert answer == {"v": 1, "ok": False, "error": {
        "code": "name_taken", "message": "Another machine already has this name"}}
    time.sleep(ONE_BEAT)
    assert status_name() == "it-mac"


def test_panel_rename_reaches_status_json(panel, paired, agent, capsys):
    agent()
    wait_for(lambda: status_name() == "it-mac", 20, "the first name in status.json")

    status, body = panel.call("PATCH", f"machines/{paired.machine_id}", {"name": "Kitchen"})
    assert status == 200 and body["machine"]["name"] == "Kitchen"

    wait_for(lambda: status_name() == "Kitchen", ONE_BEAT, "the panel's name in status.json")
    _, answer = wm_json(capsys, "status")
    assert answer["agent"]["machine_name"] == "Kitchen"
