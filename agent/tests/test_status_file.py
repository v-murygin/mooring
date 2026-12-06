"""`status.json`: the running agent's own state, written from memory for the Mac app."""
import itertools
import json
import logging
import os
import stat
import threading
import time
from pathlib import Path

import pytest

from tests import contract
from tests.test_channel import _FakeSocket, _until, no_backoff  # noqa: F401 - a fixture
from tests.test_daemon import (
    CLAIM,
    HEARTBEAT,
    NOW,
    Clock,
    FakeClient,
    Unreachable,
    fresh,
    make_daemon,
    wait_until,
)
from wm_agent import assemble, channel, localstatus, paths, statefile
from wm_agent.config import AgentConfig, Credentials
from wm_agent.daemon import ExtraThread, Timings
from wm_agent.session_map import Entry, SessionMap
from wm_agent.tmux import PaneInfo

WHOAMI = "/api/machine/whoami"
CREDS = Credentials("https://agents.murygin.app", 3, "the-machine-token")
CONFIG = AgentConfig(roots=(Path("/Users/owner/Development"),), forbidden_modes=())
ACCOUNTS = {"active": 2, "auto_running": False, "accounts": [
    {"number": 1, "email": "a@example.com", "alias": "work", "active": False,
     "usage": {"fiveHour": {"pct": 40, "resetsAt": "2026-11-22T07:00:00Z"},
               "sevenDay": {"pct": 72, "resetsAt": "2026-11-25T00:00:00Z"}},
     "login_expires_at": None}]}
KEEP_AWAKE = {"when": "sessions", "power": "ac", "display": "allow", "active": True,
              "since": "2026-11-22T03:10:05Z", "pid": 5120, "reason": "1 live session, on power",
              "remote": {"mode": "off", "battery_floor": 20, "state": "off"}}


class Wall:
    def __init__(self, t=1_795_000_000.0):
        self.t = t

    def __call__(self):
        return self.t


_made: list[localstatus.LocalStatus] = []


@pytest.fixture(autouse=True)
def _no_late_writes():
    """A change schedules a write a second later; none outlives its test."""
    yield
    while _made:
        _made.pop().remove()


def make_status(wall=None, **kwargs):
    status = localstatus.LocalStatus(CREDS, CONFIG, wall=wall or Wall(), pid=4321,
                                     version="0.5.0", **kwargs)
    _made.append(status)
    return status


def pane(session_id, *, dead=False, pid=None, generation=0, created_at=1_794_990_000):
    return PaneInfo(session_id, dead, 0 if dead else None, None, pid or session_id * 100,
                    generation, created_at=created_at)


def read_status():
    return json.loads(paths.status_path().read_text())


def no_marker(pid):
    return False


@pytest.fixture
def writes(monkeypatch):
    """Every write of this test's status file, as (monotonic time, payload), once it is on
    disk; a timer another test left behind writes elsewhere and is not counted."""
    seen = []
    real = statefile.write_json
    mine = paths.status_path()

    def record(path, payload):
        at = time.monotonic()
        real(path, payload)
        if path == mine:
            seen.append((at, payload))

    monkeypatch.setattr(localstatus.statefile, "write_json", record)
    return seen


# --- shape and content -------------------------------------------------------------------

def test_status_matches_the_contract():
    wall = Wall()
    status = make_status(wall)
    status.note_beat(True)
    status.note_panel(True)
    status.note_panes([pane(42, generation=1), pane(41, dead=True)], lambda session_id: session_id == 42)
    status.note_cswap(ACCOUNTS, "0.29.0")
    status.note_machine_name("MacBook")
    status.note_keep_awake(KEEP_AWAKE)
    wall.t += 30
    snap = status.snapshot([])
    fixture = contract.load("status-v1.json")
    contract.assert_shape(snap, fixture)
    assert next(iter(snap)) == "v" and snap["v"] == 1
    assert snap["sessions"] == [
        {"id": 42, "generation": 1, "alive": True, "waiting": True,
         "created_at": statefile.utc(1_794_990_000)},
        {"id": 41, "generation": 0, "alive": False, "waiting": False,
         "created_at": statefile.utc(1_794_990_000)}]
    assert (snap["sessions_live"], snap["sessions_waiting"]) == (1, 1)
    assert snap["written_at"] == statefile.utc(wall.t)
    assert snap["started_at"] == statefile.utc(wall.t - 30)
    assert (snap["pid"], snap["agent_version"], snap["machine_id"], snap["server"]) == (
        4321, "0.5.0", 3, "https://agents.murygin.app")
    assert snap["roots"] == ["/Users/owner/Development"]
    assert snap["keep_awake"] == KEEP_AWAKE and snap["cswap_version"] == "0.29.0"
    assert "the-machine-token" not in json.dumps(snap)


def test_a_fresh_status_has_every_key_with_nulls():
    snap = make_status().snapshot([])
    assert set(snap) == set(contract.load("status-v1.json"))
    assert snap["machine_name"] is None and snap["cswap"] is None
    assert snap["agents"] == [] and snap["accounts"] == []
    assert snap["keep_awake"] is None and snap["sessions"] == []
    assert snap["core"] == {"last_ok_at": None, "failing_since": None, "reason": None,
                            "detail": None}
    assert snap["panel"] == {"open": False, "since": None, "last_error": None}


def test_status_holds_no_title_prompt_folder_or_origin(agent_env):
    smap = SessionMap()
    smap.put(Entry(session_id=7, generation=0, pane_pid=700, origin="telegram-origin-x",
                   started_at=NOW, prompted=True, identified=True,
                   agent_session_id="claude-session-x",
                   transcript_path="/Users/owner/secret-folder/t.jsonl", agent="claude"))
    status = make_status()
    d = make_daemon(session_map=smap, panes=lambda: [pane(7, pid=700)], status=status,
                    waiting=lambda session_id: session_id == 7)
    d.monitor_panes_once()
    status.write([])
    text = paths.status_path().read_text()
    for secret in ("telegram-origin-x", "claude-session-x", "secret-folder",
                   "the-machine-token"):
        assert secret not in text
    row = read_status()["sessions"][0]
    assert set(row) == {"id", "generation", "alive", "waiting", "created_at"}
    assert row["waiting"] is True


def test_handoffs_listed(agent_env, tmp_path):
    from datetime import UTC, datetime
    from uuid import uuid4

    from wm_agent import handoff
    at = datetime.fromtimestamp(1_795_000_000, UTC)
    conversation = str(uuid4())
    handoff.write(12, "claude", conversation, str(tmp_path / "secret-folder"), 2, at)
    handoff.write(7, "claude", str(uuid4()), str(tmp_path), None, at)
    status = make_status()
    status.write([])
    written = read_status()
    # session ids and times only: neither the folder nor the conversation's id
    assert written["handoffs"] == [{"session_id": 7, "at": statefile.utc(1_795_000_000)},
                                   {"session_id": 12, "at": statefile.utc(1_795_000_000)}]
    text = paths.status_path().read_text()
    assert "secret-folder" not in text and conversation not in text
    contract.assert_shape(written, contract.load("status-v1.json"))
    handoff.remove(12)
    assert [row["session_id"] for row in make_status().snapshot([])["handoffs"]] == [7]


def test_dead_pane_listed_not_alive_and_not_counted():
    status = make_status()
    status.note_panes([pane(5, dead=True), pane(6)], lambda pid: True)
    snap = status.snapshot([])
    assert [(r["id"], r["alive"], r["waiting"]) for r in snap["sessions"]] == [
        (6, True, True), (5, False, False)]
    assert (snap["sessions_live"], snap["sessions_waiting"]) == (1, 1)
    assert status.sessions_live() == 1


def test_waiting_from_the_runtime(agent_env):
    open_requests: set[int] = set()
    status = make_status()
    d = make_daemon(panes=lambda: [pane(9, pid=901), pane(8, pid=801)], status=status,
                    waiting=open_requests.__contains__)
    d.monitor_panes_once()
    assert status.snapshot([])["sessions_waiting"] == 0
    open_requests.add(9)
    d.monitor_panes_once()
    snap = status.snapshot([])
    assert [(r["id"], r["waiting"]) for r in snap["sessions"]] == [(9, True), (8, False)]
    assert snap["sessions_waiting"] == 1
    open_requests.clear()
    d.monitor_panes_once()
    assert status.snapshot([])["sessions_waiting"] == 0


def test_an_unreadable_tmux_keeps_the_last_pane_snapshot():
    answers = [[pane(3)], None]
    status = make_status()
    d = make_daemon(panes=lambda: answers.pop(0), status=status)
    d.monitor_panes_once()
    d.monitor_panes_once()
    assert [r["id"] for r in status.snapshot([])["sessions"]] == [3]


def test_cswap_keeps_the_last_good_read_with_read_at():
    wall = Wall()
    status = make_status(wall)
    status.note_cswap(ACCOUNTS, "0.29.0")
    read_at = statefile.utc(wall.t)
    wall.t += 120
    status.note_cswap(None, None)
    snap = status.snapshot([])
    assert snap["cswap"] == {"read_at": read_at, **ACCOUNTS}
    assert snap["cswap_version"] == "0.29.0"


def test_usage_and_times_keep_every_key_in_the_contract_form():
    raw = {"active": 1, "auto_running": False, "accounts": [
        {"number": 1, "email": None, "alias": None, "active": True,
         "usage": {"fiveHour": {"pct": 12}}, "login_expires_at": "2026-12-01T00:00+02:00"},
        {"number": 2, "email": "b@example.com", "alias": "home", "active": False,
         "usage": {"fiveHour": {"resetsAt": "2026-11-22T07:00Z"},
                   "sevenDay": {"pct": 72, "resetsAt": "2026-11-25T00:00Z"}},
         "login_expires_at": "not a time"},
        {"number": 3, "email": None, "alias": None, "active": False, "usage": None,
         "login_expires_at": "2026-11-25T00:00:00"}]}
    status = make_status()
    status.note_cswap(raw, "0.29.0")
    accounts = status.snapshot([])["cswap"]
    fixture = contract.load("status-v1.json")["cswap"]
    contract.assert_shape(accounts, fixture)
    first, second, third = accounts["accounts"]
    assert first["usage"] == {"fiveHour": {"pct": 12, "resetsAt": None}, "sevenDay": None}
    assert first["login_expires_at"] == "2026-11-30T22:00:00Z"
    assert second["usage"] == {"fiveHour": {"pct": None, "resetsAt": "2026-11-22T07:00:00Z"},
                               "sevenDay": {"pct": 72, "resetsAt": "2026-11-25T00:00:00Z"}}
    assert second["login_expires_at"] is None
    assert third["usage"] is None
    assert third["login_expires_at"] is None                 # no zone: not a known instant
    for account in accounts["accounts"]:
        assert set(account) == set(fixture["accounts"][0])
        if account["usage"] is not None:
            assert set(account["usage"]) == {"fiveHour", "sevenDay"}
    assert raw["accounts"][0]["usage"] == {"fiveHour": {"pct": 12}}  # the heartbeat's copy


def test_accounts_usage_times_are_cleaned_like_the_cswap_blocks():
    rows = [{"agent": "claude", "id": 1, "label": "work", "active": True, "signed_in": True,
             "usage": {"fiveHour": {"pct": 12, "resetsAt": "2026-11-25T00:00Z"},
                       "sevenDay": {"pct": None, "resetsAt": "not a time"}}},
            {"agent": "codex", "id": 1, "label": "Codex 1", "active": True,
             "signed_in": False, "usage": None}]
    status = make_status()
    status.note_accounts(rows)
    first, second = status.snapshot([])["accounts"]
    assert first["usage"] == {"fiveHour": {"pct": 12, "resetsAt": "2026-11-25T00:00:00Z"},
                              "sevenDay": {"pct": None, "resetsAt": None}}
    assert second["usage"] is None
    assert rows[0]["usage"]["fiveHour"]["resetsAt"] == "2026-11-25T00:00Z"  # the heartbeat's copy


def test_the_cswap_reader_notes_each_good_read():
    reads = [ACCOUNTS, None]
    status = make_status()
    d = make_daemon(accounts=lambda: reads.pop(0), cswap_version=lambda: "0.29.0",
                    status=status, timings=Timings(accounts=0.0))
    d.heartbeat_once()
    assert status.snapshot([])["cswap"]["active"] == 2
    d.heartbeat_once()
    assert status.snapshot([])["cswap"]["active"] == 2


def test_agents_and_accounts_written(agent_env):
    catalog = [
        {"agent": "claude", "version": "2.1.337", "signed_in": True, "default_model": "opus",
         "models": [{"value": "opus", "label": "Opus", "efforts": []},
                    {"value": "sonnet", "label": "Sonnet", "efforts": []}]},
        {"agent": "codex", "version": "0.151.0", "signed_in": True, "models": [],
         "default_model": None},
        {"agent": "agy", "version": "1.4.9", "signed_in": False, "models": [],
         "default_model": None}]
    codex = [{"agent": "codex", "id": 1, "label": "Codex 1", "active": True,
              "signed_in": False, "usage": None},
             {"agent": "codex", "id": 2, "label": "b@example.com", "active": False,
              "signed_in": True, "usage": None}]
    status = make_status()
    d = make_daemon(status=status, accounts=lambda: ACCOUNTS, cswap_version=lambda: "0.29.0",
                    agents=lambda: catalog, codex_accounts=lambda: codex,
                    timings=Timings(accounts=0.0))
    d.heartbeat_once()
    status.write([])
    written = json.loads(paths.status_path().read_text())
    contract.assert_shape(written, contract.load("status-v1.json"))
    assert written["agents"] == [
        {"agent": "claude", "version": "2.1.337", "signed_in": True, "models": 2,
         "min_version": None, "below_min": False},
        # the first Codex folder's read wins over the probe's `signed_in`
        {"agent": "codex", "version": "0.151.0", "signed_in": False, "models": 0,
         "min_version": None, "below_min": False},
        {"agent": "agy", "version": "1.4.9", "signed_in": False, "models": 0,
         "min_version": "1.5.0", "below_min": True}]
    assert [(a["agent"], a["id"], a["signed_in"]) for a in written["accounts"]] == [
        ("claude", 1, True), ("codex", 1, False), ("codex", 2, True)]
    assert written["accounts"][0]["label"] == "work"
    assert written["cswap"]["active"] == 2 and written["cswap_version"] == "0.29.0"


# --- core ---------------------------------------------------------------------------------

def test_core_unreachable_then_recovered():
    wall = Wall()
    status = make_status(wall)
    client = FakeClient(script={f"POST {HEARTBEAT}": [200, Unreachable(), Unreachable(), 200,
                                                       Unreachable()]})
    d = make_daemon(client=client, status=status)
    d.heartbeat_once()
    ok_at = statefile.utc(wall.t)
    wall.t += 15
    d.heartbeat_once()
    failing_since = statefile.utc(wall.t)
    core = status.snapshot([])["core"]
    assert core == {"last_ok_at": ok_at, "failing_since": failing_since,
                    "reason": "unreachable", "detail": "unreachable"}
    wall.t += 15
    d.heartbeat_once()
    assert status.snapshot([])["core"]["failing_since"] == failing_since
    wall.t += 15
    d.heartbeat_once()
    recovered = statefile.utc(wall.t)
    assert status.snapshot([])["core"] == {"last_ok_at": recovered, "failing_since": None,
                                           "reason": None, "detail": None}
    wall.t += 15
    d.heartbeat_once()
    core = status.snapshot([])["core"]
    assert core["last_ok_at"] == recovered
    assert core["failing_since"] == statefile.utc(wall.t)


def test_heartbeat_401_and_claim_403_are_refused():
    status = make_status()
    d = make_daemon(client=FakeClient(script={f"POST {HEARTBEAT}": [401]}), status=status)
    d.heartbeat_once()
    core = status.snapshot([])["core"]
    assert (core["reason"], core["detail"]) == ("refused", "HTTP 401 Unauthorized")

    status = make_status()
    d = make_daemon(client=FakeClient(script={f"POST {CLAIM}": [403]}), status=status)
    d.claim_once()
    core = status.snapshot([])["core"]
    assert (core["reason"], core["detail"]) == ("refused", "HTTP 403 Forbidden")
    assert core["failing_since"] is not None


def test_a_claim_that_works_or_times_out_notes_nothing():
    status = make_status()
    d = make_daemon(client=FakeClient(script={f"POST {CLAIM}": [Unreachable(), 502]}),
                    status=status)
    d.claim_once()
    d.claim_once()
    d.claim_once()
    assert status.snapshot([])["core"]["failing_since"] is None


def test_heartbeat_502_is_http_502():
    status = make_status()
    d = make_daemon(client=FakeClient(script={f"POST {HEARTBEAT}": [502, 599]}), status=status)
    d.heartbeat_once()
    core = status.snapshot([])["core"]
    assert (core["reason"], core["detail"]) == ("http_502", "HTTP 502 Bad Gateway")
    d.heartbeat_once()
    core = status.snapshot([])["core"]
    assert (core["reason"], core["detail"]) == ("http_599", "HTTP 599")


def test_detail_cut_to_200_chars_without_query_or_header():
    status = make_status()
    status.note_beat(False, "unreachable", "x" * 300)
    assert status.snapshot([])["core"]["detail"] == "x" * 200
    status.note_beat(False, "unreachable",
                     "URLError for https://agents.example/api/x?token=abc#frag after 3 tries "
                     "X-WM-Machine-Token: sekrit\nAuthorization: Bearer sekrit2")
    detail = status.snapshot([])["core"]["detail"]
    assert detail == "URLError for https://agents.example/api/x after 3 tries"
    assert localstatus.clean_detail("refused, authorization: Bearer abc") == "refused,"
    assert localstatus.clean_detail(None) is None


def test_status_written_while_a_core_call_hangs(agent_env):
    entered, release = threading.Event(), threading.Event()

    class Hanging(FakeClient):
        def request(self, method, path, body=None, *, retry=True, timeout=None):
            entered.set()
            release.wait(10)
            return 200, {}

    status = make_status(wall=time.time)
    d = make_daemon(client=Hanging(), panes=lambda: [pane(4)], status=status,
                    timings=Timings(heartbeat=0.05, panes=0.05, alive=0.05))
    stop = threading.Event()
    runner = threading.Thread(target=d.run, args=(stop,))
    runner.start()
    try:
        assert entered.wait(2)
        assert wait_until(paths.status_path().exists)
        first = paths.status_path().stat().st_mtime_ns
        assert wait_until(lambda: paths.status_path().stat().st_mtime_ns != first)
        assert read_status()["sessions"][0]["id"] == 4
        assert not release.is_set()
    finally:
        release.set()
        stop.set()
        runner.join(10)


# --- machine name -------------------------------------------------------------------------

def test_machine_name_null_until_whoami_then_refreshed_after_10_min():
    clock = Clock()
    client = FakeClient(script={f"GET {WHOAMI}": [Unreachable(), (200, {"name": "MacBook"}),
                                                   (200, {"name": "Studio"})]})
    status = make_status()
    d = make_daemon(client=client, monotonic=clock, status=status)
    assert status.snapshot([])["machine_name"] is None
    d.heartbeat_once()
    assert wait_until(lambda: d._whoami_reader is not None and not d._whoami_reader.is_alive())
    assert status.snapshot([])["machine_name"] is None
    clock.t += 15
    d.heartbeat_once()                                       # a failed read is tried again
    assert wait_until(lambda: status.snapshot([])["machine_name"] == "MacBook")
    clock.t += 300
    d.heartbeat_once()
    clock.t += 299
    d.heartbeat_once()
    assert len([c for c in client.log if c[1] == WHOAMI]) == 2
    clock.t += 1
    d.heartbeat_once()
    assert wait_until(lambda: status.snapshot([])["machine_name"] == "Studio")
    assert [c[:2] for c in client.log if c[1] == WHOAMI] == [("GET", WHOAMI)] * 3
    assert all(k["retry"] is False for k in client.kwargs if k["path"] == WHOAMI)


def test_whoami_is_never_asked_without_a_status_file():
    client = FakeClient()
    make_daemon(client=client).heartbeat_once()
    assert not [c for c in client.log if c[1] == WHOAMI]


def test_timings_whoami_is_ten_minutes():
    assert Timings().whoami == 600.0


# --- panel --------------------------------------------------------------------------------

def test_panel_state_from_channel_open_and_failure(no_backoff):  # noqa: F811 - a fixture
    wall = Wall()
    status = make_status(wall)
    sockets = []

    def connect(url, token):
        if not sockets:
            raise TimeoutError("no answer")
        return sockets.pop(0)

    ch = channel.Channel("wss://x/ws/agent", "tok", connect=connect, interval=0.01)
    ch.on_state(status.note_panel)
    try:
        ch.start()
        assert _until(lambda: status.snapshot([])["panel"]["last_error"] == "TimeoutError")
        panel = status.snapshot([])["panel"]
        assert panel == {"open": False, "since": statefile.utc(wall.t),
                         "last_error": "TimeoutError"}
        wall.t += 60
        sockets.append(_FakeSocket())
        assert _until(lambda: status.snapshot([])["panel"]["open"])
        assert status.snapshot([])["panel"] == {"open": True, "since": statefile.utc(wall.t),
                                                "last_error": None}
    finally:
        ch.stop()


def test_failures_in_a_row_keep_the_first_failure_time():
    wall = Wall()
    status = make_status(wall)
    status.note_panel(True)
    wall.t += 10
    status.note_panel(False, "ConnectionClosedError")
    down = statefile.utc(wall.t)
    wall.t += 10
    status.note_panel(False, "TimeoutError")
    assert status.snapshot([])["panel"] == {"open": False, "since": down,
                                            "last_error": "TimeoutError"}


def test_build_wires_the_channel_state_into_the_status(monkeypatch):
    from wm_agent import tmux
    built = []

    class Recording(channel.Channel):
        def __init__(self, *args, **kwargs):
            super().__init__(*args, **kwargs)
            built.append(self)

    monkeypatch.setattr(channel, "Channel", Recording)
    monkeypatch.setattr(tmux, "list_panes", list)
    daemon = assemble.build(CONFIG, Credentials("http://127.0.0.1:9", 1, "token"))
    assert isinstance(daemon._c.status, localstatus.LocalStatus)
    assert built[0]._state_fn == daemon._c.status.note_panel


# --- writing ------------------------------------------------------------------------------

def test_alive_loop_writes_0600_atomically(agent_env, monkeypatch):
    replaced = []
    real_replace = os.replace

    def replace(src, dst):
        if Path(dst) == paths.status_path():
            replaced.append(Path(src))
        real_replace(src, dst)

    monkeypatch.setattr(os, "replace", replace)
    status = make_status(wall=time.time)
    d = make_daemon(status=status, timings=Timings(heartbeat=60, panes=60, alive=0.05))
    stop = threading.Event()
    runner = threading.Thread(target=d.run, args=(stop,))
    runner.start()
    path = paths.status_path()
    try:
        assert wait_until(lambda: len(replaced) >= 2)
        assert stat.S_IMODE(path.stat().st_mode) == 0o600
        assert read_status()["v"] == 1
    finally:
        stop.set()
        runner.join(10)
    assert all(src.parent == path.parent and src != path for src in replaced)
    assert [p.name for p in path.parent.iterdir() if "status.json" in p.name] == []


def test_status_written_within_a_second_of_a_pane_change(agent_env, writes):
    status = make_status()
    status.write([])
    status.note_panes([pane(1)], no_marker)
    assert wait_until(lambda: len(writes) == 2, timeout=1.5)
    assert writes[1][0] - writes[0][0] >= 0.99
    assert [r["id"] for r in read_status()["sessions"]] == [1]
    status.note_panes([pane(1)], no_marker)                  # nothing changed
    time.sleep(1.2)
    assert len(writes) == 2


def test_a_waiting_marker_panel_or_keep_awake_change_writes_at_once(agent_env, writes):
    status = make_status()
    status.note_panes([pane(1)], no_marker)
    assert wait_until(lambda: len(writes) == 1, timeout=0.5)
    status.note_panes([pane(1)], lambda pid: True)
    assert wait_until(lambda: len(writes) == 2, timeout=1.5)
    status.note_panel(True)
    assert wait_until(lambda: len(writes) == 3, timeout=1.5)
    status.note_keep_awake(KEEP_AWAKE)
    assert wait_until(lambda: len(writes) == 4, timeout=1.5)
    assert read_status()["keep_awake"] == KEEP_AWAKE


def test_at_most_one_write_a_second(agent_env, writes):
    status = make_status()
    began = time.monotonic()
    count = 0
    while time.monotonic() - began < 2.5:
        count += 1
        status.note_panes([pane(count)], no_marker)
        time.sleep(0.02)
    assert wait_until(lambda: writes and writes[-1][1]["sessions"][0]["id"] == count, 1.5)
    times = [at for at, _ in writes]
    assert 2 <= len(times) <= 4
    assert all(b - a >= 0.99 for a, b in itertools.pairwise(times))


def test_an_older_snapshot_never_lands_after_a_newer_one(agent_env):
    """The first writer is held at the write lock; whatever it writes once let through must
    not be older than what the second writer already wrote."""
    held, release = threading.Event(), threading.Event()

    class Gate:
        def __init__(self):
            self._lock = threading.Lock()
            self._first = True

        def __enter__(self):
            if self._first:
                self._first = False
                held.set()
                release.wait(5)
            self._lock.acquire()

        def __exit__(self, *exc):
            self._lock.release()

    status = make_status()
    status.note_machine_name("old")
    status._write_lock = Gate()
    older = threading.Thread(target=status.write, args=([],))
    older.start()
    assert held.wait(2)
    status.note_machine_name("new")
    status.write([])
    assert read_status()["machine_name"] == "new"
    release.set()
    older.join(5)
    assert read_status()["machine_name"] == "new"


def test_leftover_temps_are_removed_at_start(monkeypatch):
    from wm_agent import tmux
    state = paths.state_dir()
    state.mkdir(parents=True, exist_ok=True)
    left = [state / ".status.json.abc123.tmp", state / ".status.json.zz.tmp"]
    kept = [state / ".watchdog.json.abc123.tmp", state / "status.json"]
    for path in left + kept:
        path.write_text("{}")
    monkeypatch.setattr(tmux, "list_panes", list)
    assemble.build(CONFIG, Credentials("http://127.0.0.1:9", 1, "token"))
    assert [p.exists() for p in left] == [False, False]
    assert [p.exists() for p in kept] == [True, True]


def test_status_removed_as_soon_as_stop_is_signalled(agent_env):
    """Gone before the threads are joined: a thread that takes its time to stop must not
    leave the file looking stale instead of stopped."""
    leave = threading.Event()

    def slow(stop, on_progress):
        on_progress()
        stop.wait()
        leave.wait(5)

    status = make_status(wall=time.time)
    d = make_daemon(status=status, extra_threads=[ExtraThread("slow", 90.0, slow)],
                    timings=Timings(heartbeat=60, panes=60, alive=0.05))
    stop = threading.Event()
    runner = threading.Thread(target=d.run, args=(stop,))
    runner.start()
    try:
        assert wait_until(paths.status_path().exists)
        stop.set()
        assert wait_until(lambda: not paths.status_path().exists())
        assert runner.is_alive()                             # still joining the slow thread
    finally:
        leave.set()
        runner.join(10)
    status.write([])                                         # a late write after the stop
    status.note_panes([pane(1)], no_marker)
    time.sleep(0.1)
    assert not paths.status_path().exists()


def test_stuck_threads_listed_and_the_file_still_written(agent_env):
    clock = Clock()
    status = make_status()
    d = make_daemon(monotonic=clock, status=status)
    fresh(d)
    clock.t += 200
    fresh(d, "claim", "heartbeat", "external")
    assert d.alive_once() is False
    assert read_status()["stuck"] == ["forwarder", "panes"]
    fresh(d)
    assert d.alive_once() is True
    assert read_status()["stuck"] == []


def test_a_value_that_does_not_serialize_logs_once_and_the_loop_lives(agent_env, caplog):
    clock = Clock()
    status = make_status()
    d = make_daemon(monotonic=clock, status=status)
    fresh(d)
    alive = paths.alive_path()
    with caplog.at_level(logging.INFO, logger="wm.status"):
        status.note_keep_awake({**KEEP_AWAKE, "since": object()})
        time.sleep(0.1)                                      # the change's own write
        for _ in range(3):
            alive.unlink(missing_ok=True)
            assert d.alive_once() is True
            assert alive.exists()
        status.note_keep_awake(KEEP_AWAKE)
        assert d.alive_once() is True
    lines = [r.getMessage() for r in caplog.records if r.name == "wm.status"]
    assert lines == ["could not write the status file: TypeError",
                     "the status file is written again"]
    assert read_status()["keep_awake"] == KEEP_AWAKE


def test_a_non_finite_pct_is_written_as_null(agent_env):
    def strict(token):
        raise ValueError(f"not JSON: {token}")

    status = make_status()
    status.note_cswap({"active": 1, "auto_running": False, "accounts": [
        {"number": 1, "email": None, "alias": None, "active": True,
         "usage": {"fiveHour": {"pct": float("nan"), "resetsAt": None},
                   "sevenDay": {"pct": float("inf"), "resetsAt": None}},
         "login_expires_at": None}]}, None)
    status.write([])
    data = json.loads(paths.status_path().read_text(), parse_constant=strict)
    usage = data["cswap"]["accounts"][0]["usage"]
    assert usage == {"fiveHour": {"pct": None, "resetsAt": None},
                     "sevenDay": {"pct": None, "resetsAt": None}}


def test_write_error_logged_once_per_change(agent_env, caplog, monkeypatch):
    errors = [PermissionError(13, "Permission denied")] * 3 + [None] + [
        OSError(28, "No space left on device")] * 2
    real = statefile.write_json

    def write_json(path, payload):
        error = errors.pop(0)
        if error is not None:
            raise error
        real(path, payload)

    monkeypatch.setattr(localstatus.statefile, "write_json", write_json)
    status = make_status()
    d = make_daemon(status=status)
    fresh(d)
    with caplog.at_level(logging.INFO, logger="wm.status"):
        for _ in range(6):
            assert d.alive_once() is True
    lines = [r.getMessage() for r in caplog.records if r.name == "wm.status"]
    assert lines == ["could not write the status file: PermissionError (Permission denied)",
                     "the status file is written again",
                     "could not write the status file: OSError (No space left on device)"]


def test_launcher_pid_from_the_env_or_null(monkeypatch):
    assert make_status().snapshot([])["launcher_pid"] is None
    snap = make_status(launcher_pid=4320).snapshot([])
    assert (snap["pid"], snap["launcher_pid"]) == (4321, 4320)
    contract.assert_shape(snap, contract.load("status-v1.json"))


def test_the_agent_takes_the_launcher_pid_out_of_its_environment(agent_env, monkeypatch):
    from wm_agent import tmux
    monkeypatch.setattr(tmux, "list_panes", list)
    real_build = assemble.build
    seen = {}

    def build(config, creds, *, launcher_pid=None):
        seen["pid"], seen["env"] = launcher_pid, os.environ.get("WM_LAUNCHER_PID")
        raise SystemExit(0)

    monkeypatch.setenv("WM_LAUNCHER_PID", "4320")
    monkeypatch.setattr(assemble, "build", build)
    monkeypatch.setattr(assemble, "_setup_logging", lambda: None)
    paths.config_dir().mkdir(parents=True, exist_ok=True)
    paths.config_path().write_text('roots = ["/tmp"]\n')
    from wm_agent.config import save_credentials
    save_credentials(CREDS)
    with pytest.raises(SystemExit):
        assemble.main([])
    assert seen == {"pid": 4320, "env": None}
    daemon = real_build(CONFIG, Credentials("http://127.0.0.1:9", 1, "token"),
                        launcher_pid=4320)
    assert daemon._c.launcher_pid == 4320
    assert daemon._c.status.snapshot([])["launcher_pid"] == 4320
