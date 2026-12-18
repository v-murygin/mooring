"""The agent daemon: claim loop, heartbeat with its snapshot, pane monitor and the alive rule."""
import functools
import json
import logging
import os
import threading
import time
from datetime import UTC, datetime, timedelta
from pathlib import Path

from wm_agent import cswap, paths, tmux
from wm_agent.channel import BACKOFF_CAP_SECONDS
from wm_agent.config import AgentConfig, Credentials
from wm_agent.daemon import (
    CLAIM_MIN_INTERVAL_SECONDS,
    THREAD_BOUNDS,
    Components,
    Daemon,
    ExtraThread,
    Timings,
)
from wm_agent.http import CoreUnreachable
from wm_agent.localstatus import LocalStatus
from wm_agent.session_map import Entry, SessionMap
from wm_agent.tmux import PaneInfo
from wm_agent.types import CommandResult

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
HEARTBEAT = "/api/machine/heartbeat"
CLAIM = "/api/machine/commands/claim"


class Unreachable:
    """A scripted answer: the call raises CoreUnreachable."""


class FakeClient:
    """Records `(method, path, body)` into `log`; answers from `script`, keyed
    `"<METHOD> <path without query>"`, then with a default."""

    def __init__(self, script=None, log=None):
        self.script = {key: list(answers) for key, answers in (script or {}).items()}
        self.log = log if log is not None else []
        self.kwargs = []
        self._lock = threading.Lock()

    def request(self, method, path, body=None, *, retry=True, timeout=None):
        key = f"{method} {path.split('?')[0]}"
        with self._lock:
            self.log.append((method, path, body))
            self.kwargs.append({"path": path, "retry": retry, "timeout": timeout})
            answers = self.script.get(key)
            answer = answers.pop(0) if answers else None
        if answer is None:
            if key == f"POST {CLAIM}":
                time.sleep(0.01)
                return 200, {"command": None}
            return 200, {}
        if isinstance(answer, Unreachable):
            raise CoreUnreachable("unreachable")
        if isinstance(answer, int):
            return answer, {}
        return answer

    def posted(self, path):
        with self._lock:
            return [body for method, p, body in self.log if method == "POST" and p == path]


class FakeForwarder:
    def __init__(self, flush_results=(), log=None):
        self.flush_results = list(flush_results)
        self.log = log if log is not None else []
        self.acked_ids = set()

    def flush(self, deadline):
        ok = self.flush_results.pop(0) if self.flush_results else True
        self.log.append(("flush", ok))
        return ok

    def acked(self, event_id):
        return event_id in self.acked_ids

    def run(self, stop, on_progress=None):
        on_progress()
        stop.wait()


class FakeExternal:
    def __init__(self, log=None, failures=0):
        self.log = log if log is not None else []
        self.failures = failures

    def recheck_on_connect(self):
        self.log.append(("recheck",))
        if self.failures:
            self.failures -= 1
            raise CoreUnreachable("unreachable")

    def run(self, stop, on_progress=None):
        on_progress()
        stop.wait()


class Clock:
    def __init__(self, t=1000.0):
        self.t = t

    def __call__(self):
        return self.t


def cswap_read(active, auto=False):
    """A `heartbeat_accounts` read with accounts 1 to 3."""
    return {"active": active, "auto_running": auto,
            "accounts": [{"number": n, "email": f"{n}@example.com", "alias": None,
                          "active": n == active, "usage": None, "login_expires_at": None}
                         for n in (1, 2, 3)]}


def active_ids(beat):
    return [(a["agent"], a["id"]) for a in beat["accounts"] if a["active"]]


def make_daemon(*, client=None, forwarder=None, external=None, panes=list,
                handlers=None, session_map=None, startup_check=lambda now: None,
                accounts=lambda: {"active": 1, "accounts": [], "auto_running": False},
                folders=list, cswap_version=lambda: "claude-swap 0.29.0",
                extra_threads=(), monotonic=None, now=lambda: NOW, timings=None, status=None,
                keep_awake=None, launcher_pid=None, sleep_state=None, lid_guard=None, prs=None,
                attach=None, waiting=None, agents=None, codex_accounts=None):
    components = Components(
        client=client or FakeClient(), handlers=handlers or {}, panes=panes,
        session_map=session_map if session_map is not None else SessionMap(),
        forwarder=forwarder or FakeForwarder(), external=external or FakeExternal(),
        startup_check=startup_check, accounts=accounts, folders=folders,
        cswap_version=cswap_version,
        config=AgentConfig(roots=(Path("~/work"),), forbidden_modes=()),
        extra_threads=extra_threads, status=status, keep_awake=keep_awake, lid_guard=lid_guard,
        launcher_pid=launcher_pid, sleep_state=sleep_state, prs=prs, attach=attach,
        waiting=waiting, agents=agents, codex_accounts=codex_accounts)
    return Daemon(components, now=now, timings=timings or Timings(), monotonic=monotonic or time.monotonic)


def _heartbeat_indexes(calls):
    return [i for i, c in enumerate(calls) if c[:2] == ("POST", HEARTBEAT)]


def index_of_last_heartbeat(calls):
    return _heartbeat_indexes(calls)[-1]


def last_heartbeat(calls):
    return calls[index_of_last_heartbeat(calls)][2]


def index_of(calls, item):
    return calls.index(item)


def index_of_next(calls, kind, after):
    return next(i for i, c in enumerate(calls) if i > after and c[0] == kind)


def wait_until(predicate, timeout=2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        if predicate():
            return True
        time.sleep(0.01)
    return predicate()


def spool_lines():
    return [json.loads(line) for path in sorted(paths.spool_dir().glob("*.jsonl"))
            for line in path.read_text().splitlines()]


def fresh(daemon, *names):
    for name in names or THREAD_BOUNDS:
        daemon.progress(name)


# --- heartbeat ---------------------------------------------------------------------------

def test_the_first_heartbeat_after_an_outage_waits_for_the_spool_flush(agent_env):
    calls = []
    fwd = FakeForwarder(flush_results=[False, False, True], log=calls)
    client = FakeClient(script={f"POST {HEARTBEAT}": [Unreachable(), 200, 200]}, log=calls)
    d = make_daemon(client=client, forwarder=fwd, external=FakeExternal(log=calls),
                    panes=lambda: [PaneInfo(5, False, None, None, 99, 0)])
    assert d.heartbeat_once() is False                       # outage (beat 1 consumed the first False)
    failed_at = index_of_last_heartbeat(calls)
    d.heartbeat_once()                                       # flush misses its deadline
    assert last_heartbeat(calls)["sessions"] is None
    d.heartbeat_once()
    beat = last_heartbeat(calls)
    assert beat["sessions"] == [{"session_id": 5, "generation": 0, "pane_dead": False,
                                 "exit_status": None, "pane_pid": 99}]
    assert index_of(calls, ("flush", True)) < index_of_last_heartbeat(calls)
    # the re-check AFTER the outage, not only the startup one: between the failed beat and the next flush
    assert ("recheck",) in calls[failed_at + 1: index_of_next(calls, "flush", after=failed_at)]
    assert calls.count(("recheck",)) == 2                    # not again once a beat landed
    assert beat["pid"] == os.getpid() and isinstance(beat["agent_version"], str)
    assert beat["roots"] == [str(agent_env.home / "work")]
    assert datetime.fromisoformat(beat["boot_time"]).tzinfo is not None


def test_a_failed_recheck_stays_pending_until_it_succeeds():
    calls = []
    d = make_daemon(external=FakeExternal(log=calls, failures=1))
    assert d.heartbeat_once() is True
    assert d.heartbeat_once() is True
    d.heartbeat_once()
    assert calls == [("recheck",), ("recheck",)]


def test_snapshot_is_null_when_tmux_is_unreadable_and_empty_on_no_server():
    client = FakeClient()
    answers = [None, []]
    d = make_daemon(client=client, panes=lambda: answers.pop(0))
    d.heartbeat_once()
    assert client.posted(HEARTBEAT)[-1]["sessions"] is None
    d.heartbeat_once()
    assert client.posted(HEARTBEAT)[-1]["sessions"] == []


def test_accounts_and_folders_cadence():
    clock = Clock()
    client = FakeClient()
    account = {"value": cswap_read(1)}
    folder_list = {"value": ["/a"]}
    versions = []

    def cswap_version():
        versions.append(clock.t)
        return "claude-swap 0.29.0"

    d = make_daemon(client=client, monotonic=clock, accounts=lambda: account["value"],
                    folders=lambda: folder_list["value"], cswap_version=cswap_version,
                    handlers={"switch_account": lambda args: CommandResult("done")})

    def beat():
        d.heartbeat_once()
        return client.posted(HEARTBEAT)[-1]

    first = beat()
    assert first["accounts"] == [
        {"agent": "claude", "id": n, "label": f"{n}@example.com", "active": n == 1,
         "signed_in": True, "usage": None} for n in (1, 2, 3)]
    assert first["recent_folders"] == ["/a"]
    assert first["cswap_version"] == "claude-swap 0.29.0"
    account["value"] = cswap_read(2)
    folder_list["value"] = ["/b"]
    clock.t += 30
    assert "accounts" not in beat()                          # changed, but not re-read yet
    clock.t += 30
    sixty = beat()
    assert active_ids(sixty) == [("claude", 2)]                 # 60 s: re-read, changed, sent
    assert "recent_folders" not in sixty                     # folders wait for 300 s
    clock.t += 15
    assert "accounts" not in beat()
    clock.t += 60
    assert "accounts" not in beat()                          # re-read, unchanged, not sent

    account["value"] = cswap_read(3)
    client.script[f"POST {CLAIM}"] = [(200, {"command": {
        "id": "c1", "type": "switch_account", "session_id": None, "args": {"account": 3}}})]
    d.claim_once()
    assert wait_until(lambda: client.posted("/api/machine/commands/c1/result"))
    clock.t += 1
    assert active_ids(beat()) == [("claude", 3)]                # the next beat after the switch

    clock.t = 1000 + 300
    late = beat()
    assert late["recent_folders"] == ["/b"]
    clock.t += 300
    assert "recent_folders" not in beat()                    # unchanged
    assert versions == [1000, 1060, 1135, 1136, 1300, 1600]       # cswap re-read with accounts only


A = {"number": 7, "url": "https://github.com/o/r/pull/7", "state": "open", "checks": "passing",
     "conflict": False, "review": "none"}
B = {**A, "checks": "failing"}
LIVE3 = PaneInfo(3, False, None, None, 103, 0, cwd="/r")
LIVE4 = PaneInfo(4, False, None, None, 104, 0, cwd="/r")
DEAD5 = PaneInfo(5, True, 0, None, None, 0, cwd="/r")


class PrSource:
    """Each read waits for the beat that started it to be posted, so it lands on the next."""
    def __init__(self, value):
        self.value = value
        self.calls = []
        self.go = threading.Event()

    def __call__(self, panes):
        self.calls.append([p.session_id for p in panes])
        self.go.wait(5)
        self.go.clear()
        return dict(self.value)


def _pr_beat(d, client):
    d.heartbeat_once()
    reader = d._prs_reader
    if reader is not None and reader.is_alive():
        d._c.prs.go.set()
        assert wait_until(lambda: not reader.is_alive())
    return client.posted(HEARTBEAT)[-1]


def test_prs_cadence_and_changes_only():
    clock = Clock()
    client = FakeClient()
    source = PrSource({3: A})
    d = make_daemon(client=client, monotonic=clock, prs=source,
                    panes=lambda: [LIVE3, LIVE4, DEAD5])
    assert "prs" not in _pr_beat(d, client)                  # read started, not waited on
    assert source.calls == [[3, 4]]                          # live panes only
    clock.t += 15
    assert _pr_beat(d, client)["prs"] == {"3": A}
    clock.t += 15
    assert "prs" not in _pr_beat(d, client)
    assert len(source.calls) == 1                            # not due before Timings.prs
    clock.t += 120
    assert "prs" not in _pr_beat(d, client)                  # re-read, unchanged
    clock.t += 15
    assert "prs" not in _pr_beat(d, client) and len(source.calls) == 2
    source.value = {3: B}
    clock.t += 120
    _pr_beat(d, client)
    clock.t += 15
    assert _pr_beat(d, client)["prs"] == {"3": B}
    source.value = {3: B, 4: None}
    clock.t += 120
    _pr_beat(d, client)
    clock.t += 15
    assert _pr_beat(d, client)["prs"] == {"4": None}


def test_prs_lost_with_a_failed_beat_go_out_on_the_next_one():
    client = FakeClient(script={f"POST {HEARTBEAT}": [200, 503]})
    d = make_daemon(client=client, prs=PrSource({3: A}), panes=lambda: [LIVE3])
    _pr_beat(d, client)
    assert d.heartbeat_once() is False
    assert client.posted(HEARTBEAT)[-1]["prs"] == {"3": A}
    assert _pr_beat(d, client)["prs"] == {"3": A}
    assert "prs" not in _pr_beat(d, client)


def test_prs_absent_session_keeps_its_value():
    clock = Clock()
    client = FakeClient()
    source = PrSource({3: A})
    d = make_daemon(client=client, monotonic=clock, prs=source, panes=lambda: [LIVE3])
    _pr_beat(d, client)
    assert _pr_beat(d, client)["prs"] == {"3": A}
    source.value = {}                                        # the lookup for 3 failed
    clock.t += 120
    _pr_beat(d, client)
    assert "prs" not in _pr_beat(d, client)
    source.value = {3: A}
    clock.t += 120
    _pr_beat(d, client)
    assert "prs" not in _pr_beat(d, client)                  # still the value core has


def test_prs_none_component_sends_nothing():
    client = FakeClient()
    d = make_daemon(client=client, panes=lambda: [LIVE3])
    for _ in range(3):
        d.heartbeat_once()
    assert all("prs" not in beat for beat in client.posted(HEARTBEAT))


def test_accounts_lost_with_a_failed_beat_go_out_on_the_next_one():
    client = FakeClient(script={f"POST {HEARTBEAT}": [503]})
    d = make_daemon(client=client)
    assert d.heartbeat_once() is False
    d.heartbeat_once()
    beats = client.posted(HEARTBEAT)
    assert "accounts" in beats[0] and "accounts" in beats[1]
    d.heartbeat_once()
    assert "accounts" not in client.posted(HEARTBEAT)[-1]


def test_heartbeat_sends_agents_once_until_changed():
    client = FakeClient(script={f"POST {HEARTBEAT}": [None, None, 503]})
    entry = {"agent": "claude", "version": "2.1.337", "signed_in": True,
             "models": [{"value": "opus", "label": "Opus", "efforts": ["high"]}],
             "default_model": "opus"}
    catalog = [[entry]]
    d = make_daemon(client=client, agents=lambda: catalog[0])
    d.heartbeat_once()
    d.heartbeat_once()
    beats = client.posted(HEARTBEAT)
    # cswap's automatic switch rides on Claude's entry
    off = {"auto_switch": {"running": False}, "min_version": None, "below_min": False, "enabled": True}
    assert beats[0]["agents"] == [{**entry, **off}]
    assert "agents" not in beats[1]
    changed = {**entry, "version": "2.1.338"}
    catalog[0] = [changed]
    assert d.heartbeat_once() is False
    d.heartbeat_once()
    d.heartbeat_once()
    beats = client.posted(HEARTBEAT)
    assert beats[2]["agents"] == [{**changed, **off}] == beats[3]["agents"]
    assert "agents" not in beats[4]


def test_heartbeat_agents_carry_their_minimum_version():
    client = FakeClient()
    entries = [{"agent": "hermes", "version": "0.20.0", "signed_in": False, "models": []},
               {"agent": "agy", "version": "1.5.0", "signed_in": True, "models": []},
               {"agent": "opencode", "version": None, "signed_in": True, "models": []}]
    d = make_daemon(client=client, agents=lambda: entries)
    d.heartbeat_once()
    sent = client.posted(HEARTBEAT)[-1]["agents"]
    assert [(a["agent"], a["min_version"], a["below_min"]) for a in sent] == [
        ("hermes", "0.23.4", True), ("agy", "1.5.0", False), ("opencode", None, False)]


def test_heartbeat_accounts_list_every_agent():
    clock = Clock()
    client = FakeClient()
    codex = {"value": None}
    first = {"agent": "codex", "id": 1, "label": "me@example.com", "active": True,
             "signed_in": True, "usage": None}
    d = make_daemon(client=client, monotonic=clock, accounts=lambda: cswap_read(2, auto=True),
                    codex_accounts=lambda: codex["value"],
                    agents=lambda: [{"agent": "claude", "models": []},
                                    {"agent": "codex", "models": []}])

    def beat():
        d.heartbeat_once()
        return client.posted(HEARTBEAT)[-1]

    sent = beat()
    assert [(a["agent"], a["id"]) for a in sent["accounts"]] == [("claude", n) for n in (1, 2, 3)]
    no_min = {"min_version": None, "below_min": False, "enabled": True}
    assert sent["agents"] == [{"agent": "claude", "models": [],
                               "auto_switch": {"running": True}, **no_min},
                              {"agent": "codex", "models": [], **no_min}]
    codex["value"] = [first]                    # the Codex read lands between cswap reads
    clock.t += 15
    sent = beat()
    assert sent["accounts"][-1] == first and len(sent["accounts"]) == 4
    assert active_ids(sent) == [("claude", 2), ("codex", 1)]
    clock.t += 15
    assert "accounts" not in beat()
    codex["value"] = [{**first, "usage": {"fiveHour": {"pct": 40, "resetsAt": None},
                                          "sevenDay": None}}]
    clock.t += 15
    assert beat()["accounts"][-1]["usage"]["fiveHour"]["pct"] == 40


def test_a_mac_without_cswap_still_sends_its_codex_accounts():
    client = FakeClient()
    first = {"agent": "codex", "id": 1, "label": "Codex 1", "active": True,
             "signed_in": False, "usage": None}

    def missing():
        raise cswap.CswapMissing("not installed")

    d = make_daemon(client=client, accounts=missing, codex_accounts=lambda: [first])
    d.heartbeat_once()
    assert client.posted(HEARTBEAT)[-1]["accounts"] == [first]


def test_a_failed_cswap_read_leaves_claude_out_and_keeps_the_other_agents_accounts():
    clock = Clock()
    client = FakeClient()
    reads = [None, cswap_read(1), None]
    first = {"agent": "codex", "id": 1, "label": "me@example.com", "active": True,
             "signed_in": True, "usage": None}
    codex = {"value": [first]}
    d = make_daemon(client=client, monotonic=clock, accounts=lambda: reads.pop(0),
                    codex_accounts=lambda: codex["value"])

    def beat():
        d.heartbeat_once()
        return client.posted(HEARTBEAT)[-1]

    # cswap is installed but fails: Codex's accounts go without Claude's
    assert beat()["accounts"] == [first]
    clock.t += 61
    assert [a["agent"] for a in beat()["accounts"]] == ["claude"] * 3 + ["codex"]
    clock.t += 61
    assert "accounts" not in beat()         # a later failure keeps the last Claude list
    codex["value"] = [{**first, "label": "other@example.com"}]
    clock.t += 15
    sent = beat()["accounts"]
    assert [a["agent"] for a in sent] == ["claude"] * 3 + ["codex"]
    assert sent[-1]["label"] == "other@example.com"


def test_a_failed_cswap_read_with_no_other_accounts_sends_none():
    client = FakeClient()
    d = make_daemon(client=client, accounts=lambda: None, codex_accounts=lambda: None)
    d.heartbeat_once()
    assert "accounts" not in client.posted(HEARTBEAT)[-1]


def test_the_codex_catalog_entry_follows_the_accounts_sign_in():
    client = FakeClient()
    codex = {"value": [{"agent": "codex", "id": 1, "label": "Codex 1", "active": True,
                        "signed_in": False, "usage": None}]}
    entry = {"agent": "codex", "version": "0.151.0", "signed_in": False, "models": []}
    d = make_daemon(client=client, accounts=lambda: cswap_read(1),
                    codex_accounts=lambda: codex["value"],
                    agents=lambda: [{"agent": "claude", "models": []}, dict(entry)])

    def beat():
        d.heartbeat_once()
        return client.posted(HEARTBEAT)[-1]

    assert beat()["agents"][1]["signed_in"] is False
    codex["value"] = [{**codex["value"][0], "signed_in": True}]
    assert beat()["agents"][1]["signed_in"] is True


def test_heartbeat_without_a_catalog_has_no_agents():
    client = FakeClient()
    make_daemon(client=client).heartbeat_once()
    # an empty catalog (a lost cache, no answer yet) never overwrites core's last list
    make_daemon(client=client, agents=list).heartbeat_once()
    assert all("agents" not in beat for beat in client.posted(HEARTBEAT))


def test_a_hung_cswap_never_holds_a_beat_and_lands_on_a_later_one():
    clock = Clock()
    client = FakeClient()
    release = threading.Event()
    reads = []

    def accounts():
        reads.append(clock.t)
        release.wait(10)
        return cswap_read(2)

    d = make_daemon(client=client, monotonic=clock, accounts=accounts,
                    timings=Timings(accounts_wait=0.05))
    t0 = time.monotonic()
    d.heartbeat_once()
    assert time.monotonic() - t0 < 1.0
    first = client.posted(HEARTBEAT)[-1]
    assert "accounts" not in first and first["cswap_version"] is None
    clock.t += 120                                           # due again, but still in flight
    t0 = time.monotonic()
    d.heartbeat_once()
    assert time.monotonic() - t0 < 0.04 and len(reads) == 1  # never waited on, never doubled
    release.set()
    assert wait_until(lambda: not d._accounts_reader.is_alive())
    d.heartbeat_once()
    landed = client.posted(HEARTBEAT)[-1]
    assert active_ids(landed) == [("claude", 2)] and landed["cswap_version"] == "claude-swap 0.29.0"


def test_a_failed_accounts_read_skips_the_version():
    versions = []
    d = make_daemon(accounts=lambda: None,
                    cswap_version=lambda: versions.append(1) or "claude-swap 0.29.0")
    d.heartbeat_once()
    assert versions == []


def test_a_start_with_an_account_does_not_reread_accounts():
    # a session pinned to an account runs through `cswap run`: the Mac's active account stays put
    clock = Clock()
    client = FakeClient()
    reads = []
    d = make_daemon(client=client, monotonic=clock,
                    accounts=lambda: reads.append(1) or {"active": len(reads)},
                    handlers={"start": lambda args: CommandResult("done"),
                              "resume": lambda args: CommandResult("done")})
    d.heartbeat_once()
    for command_id, kind in (("c9", "start"), ("c10", "resume")):
        client.script[f"POST {CLAIM}"] = [(200, {"command": {
            "id": command_id, "type": kind, "session_id": 3, "args": {"account": 2}}})]
        d.claim_once()
        assert wait_until(functools.partial(
            client.posted, f"/api/machine/commands/{command_id}/result"))
        clock.t += 1
        d.heartbeat_once()
    assert len(reads) == 1 and "accounts" not in client.posted(HEARTBEAT)[-1]


def test_marker_rereads_accounts_and_is_deleted(agent_env):
    clock = Clock()
    client = FakeClient()
    reads = []
    d = make_daemon(client=client, monotonic=clock,
                    accounts=lambda: reads.append(1) or cswap_read(len(reads)))
    fresh(d)
    d.heartbeat_once()
    marker = paths.accounts_reread_path()
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()
    d.alive_once()
    assert not marker.exists()
    clock.t += 1
    d.heartbeat_once()
    assert len(reads) == 2 and active_ids(client.posted(HEARTBEAT)[-1]) == [("claude", 2)]


def test_no_marker_leaves_the_accounts_cadence_alone(agent_env):
    clock = Clock()
    reads = []
    d = make_daemon(monotonic=clock, accounts=lambda: reads.append(1) or {"active": 1})
    fresh(d)
    d.heartbeat_once()
    d.alive_once()
    clock.t += 1
    d.heartbeat_once()
    assert len(reads) == 1


def test_stale_marker_deleted_at_start(agent_env):
    marker = paths.accounts_reread_path()
    marker.parent.mkdir(parents=True, exist_ok=True)
    marker.touch()
    make_daemon()
    assert not marker.exists()


def test_heartbeat_name_reaches_status_within_one_beat(agent_env):
    status = _status()
    client = FakeClient({f"POST {HEARTBEAT}": [(200, {"ok": True, "name": "Studio"})]})
    d = make_daemon(client=client, status=status)
    d.heartbeat_once()
    assert status.snapshot([])["machine_name"] == "Studio"
    client.script[f"POST {HEARTBEAT}"] = [(200, {"ok": True})]
    d.heartbeat_once()
    assert status.snapshot([])["machine_name"] == "Studio"


# --- claim loop --------------------------------------------------------------------------

def test_commands_run_in_parallel_threads():
    client = FakeClient(script={f"POST {CLAIM}": [
        (200, {"command": {"id": "c1", "type": "stop", "session_id": 4, "args": {}}}),
        (200, {"command": {"id": "c2", "type": "list_dir", "session_id": None,
                           "args": {"path": "/x"}}}),
    ]})
    release = threading.Event()
    seen = []

    def stop(args):
        seen.append(args)
        release.wait(5)
        return CommandResult("done")

    def list_dir(args):
        seen.append(args)
        return CommandResult("done", None, {"entries": []})

    d = make_daemon(client=client, handlers={"stop": stop, "list_dir": list_dir})
    d.claim_once()
    d.claim_once()
    assert wait_until(lambda: client.posted("/api/machine/commands/c2/result"))
    assert client.posted("/api/machine/commands/c2/result") == [
        {"status": "done", "detail": None, "data": {"entries": []}}]
    assert client.posted("/api/machine/commands/c1/result") == []
    release.set()
    assert wait_until(lambda: client.posted("/api/machine/commands/c1/result"))
    assert {"command_id": "c1", "session_id": 4} in seen
    assert {"path": "/x", "command_id": "c2", "session_id": None} in seen
    claim = client.kwargs[0]
    assert claim == {"path": CLAIM + "?wait=25", "retry": False, "timeout": 35.0}
    assert client.log[0][2] == {}


def test_an_unknown_or_raising_handler_still_posts_a_failed_result():
    def boom(args):
        raise RuntimeError("secret text")

    client = FakeClient(script={f"POST {CLAIM}": [
        (200, {"command": {"id": "u1", "type": "x", "session_id": None, "args": {}}}),
        (200, {"command": {"id": "u2", "type": "stop", "session_id": 1, "args": {}}}),
    ]})
    d = make_daemon(client=client, handlers={"stop": boom})
    d.claim_once()
    d.claim_once()
    assert wait_until(lambda: client.posted("/api/machine/commands/u2/result"))
    assert wait_until(lambda: client.posted("/api/machine/commands/u1/result"))
    assert client.posted("/api/machine/commands/u1/result") == [
        {"status": "failed", "detail": "unknown command type x", "data": None}]
    raised = client.posted("/api/machine/commands/u2/result")[0]
    assert raised["status"] == "failed" and "RuntimeError" in raised["detail"]
    assert "secret" not in raised["detail"]


def test_a_result_post_retries_until_core_answers():
    client = FakeClient(script={"POST /api/machine/commands/r1/result": [Unreachable(), 503]})
    client.script[f"POST {CLAIM}"] = [
        (200, {"command": {"id": "r1", "type": "list_dir", "session_id": None, "args": {}}})]
    d = make_daemon(client=client, handlers={"list_dir": lambda args: CommandResult("done")})
    d.claim_once()
    assert wait_until(lambda: len(client.posted("/api/machine/commands/r1/result")) == 3,
                      timeout=8)


def test_a_refused_token_backs_off_without_exiting(caplog):
    clock = Clock()
    client = FakeClient(script={f"POST {CLAIM}": [401, 401, 401]})
    d = make_daemon(client=client, monotonic=clock)
    with caplog.at_level(logging.INFO):
        for _ in range(3):
            clock.t += 100
            fresh(d, "heartbeat", "panes", "forwarder", "external")
            d.claim_once()                                   # no exception
            assert d.alive_once() is True                    # the claim loop still marks progress
            assert d._claim_delay == BACKOFF_CAP_SECONDS
    refused = [r for r in caplog.records if "machine token refused - re-pair this Mac" in r.message]
    assert len(refused) == 1


def test_an_unreachable_core_walks_the_ladder_and_a_command_resets_it():
    client = FakeClient(script={f"POST {CLAIM}": [Unreachable(), Unreachable(), Unreachable(),
                                                  (200, {"command": None})]})
    d = make_daemon(client=client)
    delays = []
    for _ in range(3):
        d.claim_once()
        delays.append(d._claim_delay)
    assert 0 < delays[0] <= 1 < delays[2] <= 4
    d.claim_once()
    assert d._claim_delay <= CLAIM_MIN_INTERVAL_SECONDS
    client.script[f"POST {CLAIM}"] = [Unreachable()]
    d.claim_once()
    assert 0 < d._claim_delay <= 1                           # the ladder starts over


def test_an_empty_claim_answered_at_once_waits_a_second_before_the_next():
    # a core or proxy that does not long-poll must not make the loop spin
    clock = Clock()
    client = FakeClient(script={f"POST {CLAIM}": [(200, {"command": None}),
                                                  (200, {"command": None})]})
    d = make_daemon(client=client, monotonic=clock)
    d.claim_once()
    assert d._claim_delay == CLAIM_MIN_INTERVAL_SECONDS
    clock.t += 0.25
    d.claim_once()
    assert d._claim_delay == CLAIM_MIN_INTERVAL_SECONDS


def test_a_claimed_command_is_followed_by_the_next_claim_at_once():
    # a queued burst is taken back to back, not at one per second
    clock = Clock()
    command = {"id": "c1", "type": "x", "session_id": None, "args": {}}
    client = FakeClient(script={f"POST {CLAIM}": [(200, {"command": command})]})
    d = make_daemon(client=client, monotonic=clock)
    d.claim_once()
    assert d._claim_delay == 0.0


def test_a_long_poll_that_waited_claims_again_at_once():
    clock = Clock()

    class Waiting(FakeClient):
        def request(self, method, path, body=None, *, retry=True, timeout=None):
            clock.t += 25.0                                  # core held the poll open
            return 200, {"command": None}

    d = make_daemon(client=Waiting(), monotonic=clock)
    d.claim_once()
    assert d._claim_delay == 0
    clock_short = Clock()

    class Partial(FakeClient):
        def request(self, method, path, body=None, *, retry=True, timeout=None):
            clock_short.t += 0.75
            return 200, {"command": None}

    d = make_daemon(client=Partial(), monotonic=clock_short)
    d.claim_once()
    assert d._claim_delay == 0.25


# --- pane monitor ------------------------------------------------------------------------

def test_dead_pane_spools_one_end_event_and_is_killed_only_after_ack_plus_10_min(monkeypatch):
    clock = Clock()
    kills = []
    monkeypatch.setattr(tmux, "kill_dead", lambda sid, gen: kills.append((sid, gen)) or True)
    fwd = FakeForwarder()
    smap = SessionMap()
    smap.put(Entry(5, 0, 501, "platform", NOW, True, True, None, None, "claude"))
    checks = []
    panes = [PaneInfo(5, True, 137, "kill", 501, 0)]
    d = make_daemon(forwarder=fwd, session_map=smap, monotonic=clock, panes=lambda: panes,
                    startup_check=checks.append)
    d.monitor_panes_once()
    d.monitor_panes_once()
    ended = [line for line in spool_lines() if line["type"] == "wm.ended"]
    assert len(ended) == 1
    end = ended[0]
    assert (end["session_id"], end["generation"], end["agent_pid"]) == (5, 0, 501)
    assert end["fields"] == {"exit_status": 137, "pane_dead": True, "signal": "kill"}
    assert checks == [NOW, NOW]

    clock.t += 700
    d.monitor_panes_once()
    assert kills == []                                       # not acked yet
    fwd.acked_ids.add(end["event_id"])
    d.monitor_panes_once()                                   # the ack time is noted here
    clock.t += 599
    d.monitor_panes_once()
    assert kills == []
    clock.t += 1
    d.monitor_panes_once()
    assert kills == [(5, 0)]
    assert smap.get(5) is None
    panes.clear()                                            # the pane is gone
    clock.t += 600
    d.monitor_panes_once()
    assert kills == [(5, 0)]
    assert len([line for line in spool_lines() if line["type"] == "wm.ended"]) == 1


def test_a_dead_pane_with_no_pid_ends_and_reaps_under_the_pid_the_map_knew(monkeypatch):
    clock = Clock()
    kills = []
    monkeypatch.setattr(tmux, "kill_dead", lambda sid, gen: kills.append((sid, gen)) or True)
    fwd = FakeForwarder()
    smap = SessionMap()
    smap.put(Entry(5, 1, 501, "platform", NOW, True, True, None, None, "claude"))
    d = make_daemon(forwarder=fwd, session_map=smap, monotonic=clock,
                    panes=lambda: [PaneInfo(5, True, 3, None, None, 1, stopped=True)])
    d.monitor_panes_once()
    [end] = [line for line in spool_lines() if line["type"] == "wm.ended"]
    assert end["agent_pid"] == 501
    fwd.acked_ids.add(end["event_id"])
    d.monitor_panes_once()
    assert kills == [(5, 1)] and smap.get(5) is None


def test_a_stopped_pane_is_killed_at_the_ack_with_no_linger(monkeypatch):
    # an owner's stopped session must not stay on the private socket
    clock = Clock()
    kills = []
    monkeypatch.setattr(tmux, "kill_dead", lambda sid, gen: kills.append((sid, gen)) or True)
    fwd = FakeForwarder()
    smap = SessionMap()
    smap.put(Entry(5, 2, 501, "platform", NOW, True, True, None, None, "claude"))
    panes = [PaneInfo(5, True, 130, None, 501, 2, stopped=True),
             PaneInfo(6, True, 1, None, 601, 0)]               # a crash keeps its linger
    for sid in (5, 6):
        paths.attachments_dir(sid).mkdir(parents=True)
    (paths.attachments_dir(6) / "a.png").write_bytes(b"x")
    d = make_daemon(forwarder=fwd, session_map=smap, monotonic=clock, panes=lambda: panes)
    d.monitor_panes_once()
    assert kills == []                                       # core does not have the end yet
    fwd.acked_ids.update(line["event_id"] for line in spool_lines()
                         if line["type"] == "wm.ended")
    d.monitor_panes_once()
    assert kills == [(5, 2)] and smap.get(5) is None
    assert not paths.attachments_dir(5).exists()             # empty: gone with it
    assert (paths.attachments_dir(6) / "a.png").exists()     # files: the sweep's
    panes.pop(0)                                             # gone
    clock.t += 599
    d.monitor_panes_once()
    assert kills == [(5, 2)]
    clock.t += 1
    d.monitor_panes_once()
    assert kills == [(5, 2), (6, 0)]
    assert (paths.attachments_dir(6) / "a.png").exists()


def test_a_generation_change_before_the_linger_drops_the_end_with_no_kill(monkeypatch):
    clock = Clock()
    kills = []
    monkeypatch.setattr(tmux, "kill_dead", lambda sid, gen: kills.append((sid, gen)) or True)
    fwd = FakeForwarder()
    panes = [PaneInfo(6, True, 0, None, 601, 0)]
    d = make_daemon(forwarder=fwd, monotonic=clock, panes=lambda: list(panes))
    d.monitor_panes_once()
    fwd.acked_ids.update(line["event_id"] for line in spool_lines())
    d.monitor_panes_once()
    panes[0] = PaneInfo(6, False, None, None, 602, 1)        # resumed
    clock.t += 300
    d.monitor_panes_once()
    clock.t += 600
    d.monitor_panes_once()
    assert kills == []


def test_a_kill_pass_keeps_an_entry_a_resume_already_replaced(monkeypatch):
    clock = Clock()
    smap = SessionMap()
    fwd = FakeForwarder()
    d = make_daemon(forwarder=fwd, session_map=smap, monotonic=clock,
                    panes=lambda: [PaneInfo(8, True, 0, None, 801, 0)])
    d.monitor_panes_once()
    fwd.acked_ids.update(line["event_id"] for line in spool_lines())
    d.monitor_panes_once()
    resumed = Entry(8, 1, 802, "platform", NOW, False, False, None, None, "claude")
    smap.put(resumed)                                        # a resume landed under the lock first
    monkeypatch.setattr(tmux, "kill_dead", lambda sid, gen: False)
    clock.t += 600
    d.monitor_panes_once()
    assert smap.get(8) == resumed


def test_the_pane_monitor_adds_a_pane_missing_from_the_map_and_attaches_a_live_one():
    smap = SessionMap()
    a6 = Entry(9, 2, 901, "platform", NOW, True, False, "abc", None, "claude")
    smap.put(a6)
    attached = []
    d = make_daemon(session_map=smap, attach=attached.append,
                    panes=lambda: [PaneInfo(7, False, None, None, 701, 3, agent="claude"),
                                   PaneInfo(8, True, 0, None, 801, 1),
                                   PaneInfo(9, False, None, None, 999, 2)])
    d.monitor_panes_once()
    assert smap.get(7) == Entry(7, 3, 701, "platform", NOW, False, True, None, None, "claude")
    assert smap.get(9) == a6                                 # an entry already put stays
    assert attached == [smap.get(7)]                         # the dead pane 8 is not attached


def test_the_pane_monitor_does_nothing_when_tmux_is_unreadable():
    checks = []
    smap = SessionMap()
    d = make_daemon(session_map=smap, panes=lambda: None, startup_check=checks.append)
    d.monitor_panes_once()
    assert checks == [] and smap.entries() == [] and spool_lines() == []


# --- alive -------------------------------------------------------------------------------

def _old_alive_file():
    path = paths.alive_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    path.touch()
    os.utime(path, (1_000_000, 1_000_000))
    return path


def test_alive_is_not_touched_when_a_thread_is_stuck(caplog):
    clock = Clock()
    d = make_daemon(monotonic=clock)
    path = _old_alive_file()
    fresh(d)
    clock.t += 200
    fresh(d, "claim", "heartbeat", "panes", "external")
    with caplog.at_level(logging.INFO):
        assert d.alive_once() is False
        assert d.alive_once() is False
    assert path.stat().st_mtime == 1_000_000
    assert len([r for r in caplog.records if "forwarder" in r.message]) == 1
    d.progress("forwarder")
    assert d.alive_once() is True
    assert path.stat().st_mtime > 1_000_000


def test_a_stuck_extra_thread_stops_the_alive_file():
    clock = Clock()
    channel = ExtraThread("channel", 90.0, lambda stop, on_progress: None)
    d = make_daemon(monotonic=clock, extra_threads=[channel])
    path = _old_alive_file()
    d.progress("channel")                                    # reported once, then blocks
    clock.t += 100
    fresh(d)
    assert d.alive_once() is False
    assert path.stat().st_mtime == 1_000_000
    d.progress("channel")
    assert d.alive_once() is True

    silent = ExtraThread("tailer", 30.0, lambda stop, on_progress: None)
    quiet = make_daemon(monotonic=clock, extra_threads=[silent])
    fresh(quiet)
    assert quiet.alive_once() is True                        # inside its bound
    clock.t += 31
    fresh(quiet)
    assert quiet.alive_once() is False                       # never reported: stuck after 30 s


def test_alive_once_writes_status_even_when_stuck():
    clock = Clock()
    status = LocalStatus(Credentials("https://x", 3, "t"),
                         AgentConfig(roots=(), forbidden_modes=()))
    d = make_daemon(monotonic=clock, status=status)
    alive = _old_alive_file()
    clock.t += 200
    fresh(d, "claim", "heartbeat", "panes", "external")
    assert d.alive_once() is False
    assert alive.stat().st_mtime == 1_000_000
    assert json.loads(paths.status_path().read_text())["stuck"] == ["forwarder"]


def test_run_starts_every_thread_with_its_progress_and_stops():
    clock = Clock()
    started = threading.Event()

    def channel(stop, on_progress):
        on_progress()
        started.set()
        stop.wait()

    d = make_daemon(monotonic=clock, extra_threads=[ExtraThread("channel", 90.0, channel)],
                    timings=Timings(heartbeat=0.05, panes=0.05, alive=0.05))
    clock.t += 1000                                          # every registration is now stale
    stop = threading.Event()
    runner = threading.Thread(target=d.run, args=(stop,))
    runner.start()
    assert started.wait(2)
    assert wait_until(d.alive_once)                          # every thread reported under run
    stop.set()
    runner.join(10)
    assert not runner.is_alive()


def test_timings_defaults():
    assert Timings() == Timings(15.0, 3.0, 25, 35.0, 60.0, 300.0, 600.0, 5.0, 120.0, 10.0, 2.0)
    assert THREAD_BOUNDS == {"claim": 90.0, "heartbeat": 90.0, "panes": 30.0,
                             "forwarder": 90.0, "external": 30.0}
    assert timedelta(seconds=Timings().ack_linger) == timedelta(minutes=10)
    assert timedelta(seconds=Timings().whoami) == timedelta(minutes=10)


# --- keep-awake ----------------------------------------------------------------------------

class RecordingKeepAwake:
    def __init__(self, fail=None):
        self.ticks = []
        self.stopped = 0
        self.fail = fail

    def tick(self, live, config):
        self.ticks.append((live, config))
        if self.fail is not None:
            raise self.fail
        return {"when": config.when, "power": config.power, "display": config.display,
                "active": live > 0, "since": None, "pid": None, "reason": f"{live}"}

    def stop(self):
        self.stopped += 1


def _status():
    return LocalStatus(Credentials("https://x", 3, "t"),
                       AgentConfig(roots=(), forbidden_modes=()))


def test_alive_loop_ticks_keep_awake_and_the_status_carries_it(agent_env):
    from tests.test_keepawake import FakeSpawn, Power
    from wm_agent.keepawake import KeepAwake

    status = _status()
    spawn = FakeSpawn()
    d = make_daemon(status=status,
                    keep_awake=KeepAwake(agent_pid=os.getpid(), spawn=spawn, battery=Power()))
    fresh(d)
    assert d.alive_once() is True
    written = json.loads(paths.status_path().read_text())["keep_awake"]
    assert written["active"] is False and written["reason"] == "off: no live session"
    assert spawn.procs == []
    status.note_panes([PaneInfo(42, False, None, None, 777, 1)], lambda pid: True)
    assert d.alive_once() is True
    assert spawn.last.argv[1:] == ["-i", "-w", str(os.getpid())]
    written = json.loads(paths.status_path().read_text())["keep_awake"]
    assert written["active"] is True and written["pid"] == spawn.last.pid
    assert written["reason"] == "1 live session, on power"
    status.remove()


def test_config_reread_only_on_mtime_change(agent_env, monkeypatch):
    from wm_agent import daemon as daemon_module
    from wm_agent.config import KeepAwakeConfig, load_keep_awake

    loads = []

    def counting():
        loads.append(1)
        return load_keep_awake()

    monkeypatch.setattr(daemon_module, "load_keep_awake", counting)
    awake = RecordingKeepAwake()
    status = _status()
    d = make_daemon(status=status, keep_awake=awake)
    for _ in range(3):
        d.alive_once()
    assert loads == [] and {c for _, c in awake.ticks} == {KeepAwakeConfig()}
    paths.config_dir().mkdir(parents=True)
    paths.config_path().write_text('[keep_awake]\nwhen = "always"\n')
    os.utime(paths.config_path(), (1_000_000, 1_000_000))
    for _ in range(3):
        d.alive_once()
    assert len(loads) == 1 and awake.ticks[-1][1] == KeepAwakeConfig(when="always")
    paths.config_path().write_text('[keep_awake]\nwhen = "off"\n')
    os.utime(paths.config_path(), (1_000_005, 1_000_005))
    d.alive_once()
    d.alive_once()
    assert len(loads) == 2 and awake.ticks[-1][1] == KeepAwakeConfig(when="off")
    paths.config_path().unlink()
    d.alive_once()
    assert len(loads) == 3 and awake.ticks[-1][1] == KeepAwakeConfig()
    status.remove()


def test_the_config_loaded_at_start_is_used_until_the_file_changes(agent_env):
    from wm_agent.config import KeepAwakeConfig

    awake = RecordingKeepAwake()
    status = _status()
    components = make_daemon()._c
    components.config = AgentConfig(roots=(), forbidden_modes=(),
                                    keep_awake=KeepAwakeConfig(when="off"))
    components.status, components.keep_awake = status, awake
    d = Daemon(components)
    d.alive_once()
    assert awake.ticks == [(0, KeepAwakeConfig(when="off"))]
    status.remove()


def test_a_raising_keep_awake_tick_logs_once_and_alive_goes_on(agent_env, caplog):
    status = _status()
    d = make_daemon(status=status, keep_awake=RecordingKeepAwake(fail=RuntimeError("x")))
    fresh(d)
    with caplog.at_level(logging.WARNING, logger="wm.daemon"):
        assert d.alive_once() is True
        assert d.alive_once() is True
    assert len([r for r in caplog.records if "keep awake" in r.message]) == 1
    assert paths.status_path().exists()
    status.remove()


def test_run_stops_keep_awake_on_the_way_out(agent_env):
    awake = RecordingKeepAwake()
    status = _status()
    d = make_daemon(status=status, keep_awake=awake,
                    timings=Timings(heartbeat=0.05, panes=0.05, alive=0.05))
    stop = threading.Event()
    runner = threading.Thread(target=d.run, args=(stop,))
    runner.start()
    assert wait_until(lambda: awake.ticks)
    stop.set()
    runner.join(10)
    assert not runner.is_alive() and awake.stopped == 1
    assert not paths.status_path().exists()


def test_alive_tick_takes_the_clean_stop_when_orphaned(caplog):
    d = make_daemon(launcher_pid=os.getppid() + 100_000)
    path = _old_alive_file()
    fresh(d)
    stop = threading.Event()
    with caplog.at_level(logging.WARNING, logger="wm.daemon"):
        runner = threading.Thread(target=d.run, args=(stop,), daemon=True)
        runner.start()
        runner.join(5)
    assert not runner.is_alive() and stop.is_set()
    assert [r.message for r in caplog.records].count("launcher gone, exiting") == 1
    assert path.stat().st_mtime == 1_000_000


def test_no_launcher_env_never_orphaned():
    for pid in (None, os.getppid()):
        d = make_daemon(launcher_pid=pid)
        _old_alive_file()
        fresh(d)
        assert d.alive_once() is True
        assert not d._stop.is_set()


def test_an_edit_between_the_config_load_and_the_daemon_is_read_on_the_first_tick(agent_env):
    from wm_agent.config import KeepAwakeConfig

    # `build()` loads the config, then spends a tmux call and imports before the daemon
    # exists; config.toml written in that window already has its final mtime at init.
    awake = RecordingKeepAwake()
    status = _status()
    components = make_daemon()._c
    components.config = AgentConfig(roots=(), forbidden_modes=(),
                                    keep_awake=KeepAwakeConfig(when="off"))
    components.status, components.keep_awake = status, awake
    paths.config_dir().mkdir(parents=True)
    paths.config_path().write_text('[keep_awake]\nwhen = "always"\n')
    d = Daemon(components)
    d.alive_once()
    assert awake.ticks == [(0, KeepAwakeConfig(when="always"))]
    status.remove()


def test_every_heartbeat_carries_the_sleep_state(agent_env):
    client = FakeClient()
    states = iter([{"lid": "closed", "sleep_disabled": False, "dark_wake": True}, None])
    d = make_daemon(client=client, sleep_state=lambda: next(states))
    d.heartbeat_once()
    d.heartbeat_once()
    first, second = client.posted(HEARTBEAT)[-2:]
    assert first["power"] == {"lid": "closed", "sleep_disabled": False, "dark_wake": True}
    assert second["power"] is None                           # ioreg failed: sent as unknown


def test_a_heartbeat_without_a_sleep_reader_has_no_power(agent_env):
    client = FakeClient()
    make_daemon(client=client).heartbeat_once()
    assert "power" not in client.posted(HEARTBEAT)[-1]


class RecordingLidGuard:
    def __init__(self):
        self.ticks, self.stopped = [], False

    def tick(self, live, config):
        self.ticks.append((live, config))
        return {"mode": config.lid, "battery_floor": 20, "state": "off"}

    def stop(self):
        self.stopped = True


def test_remote_access_ticks_with_keep_awake_and_lands_in_its_state(agent_env):
    status = _status()
    lid = RecordingLidGuard()
    d = make_daemon(status=status, keep_awake=RecordingKeepAwake(), lid_guard=lid)
    d.alive_once()
    assert len(lid.ticks) == 1
    written = json.loads(paths.status_path().read_text())["keep_awake"]
    assert written["remote"] == {"mode": "off", "battery_floor": 20, "state": "off"}
    status.remove()


def test_a_staged_handoff_is_published_only_once_core_has_the_end(monkeypatch, tmp_path):
    # `mooring continue` must not run before core ended the row, or the next run makes a new row
    from uuid import uuid4

    from wm_agent import handoff
    monkeypatch.setattr(tmux, "kill_dead", lambda sid, gen: True)
    fwd = FakeForwarder()
    handoff.stage(5, 2, "claude", str(uuid4()), str(tmp_path), None, NOW)
    handoff.stage(6, 0, "claude", str(uuid4()), str(tmp_path), None, NOW)  # no such pane
    d = make_daemon(forwarder=fwd, panes=lambda: [PaneInfo(5, True, 0, None, 501, 2,
                                                           stopped=True)])
    d.monitor_panes_once()
    assert handoff.read(5) is None                           # the end is spooled, not acked
    fwd.acked_ids.update(line["event_id"] for line in spool_lines()
                         if line["type"] == "wm.ended")
    d.monitor_panes_once()
    assert handoff.read(5) is not None and handoff.read(6) is None


def test_a_handoff_staged_after_the_ack_is_published_on_the_next_pass(monkeypatch, tmp_path):
    # the stop stages before it marks the pane stopped; an unmarked pane lingers, so a later
    # pass still finds the staged record
    from uuid import uuid4

    from wm_agent import handoff
    monkeypatch.setattr(tmux, "kill_dead", lambda sid, gen: True)
    fwd = FakeForwarder()
    d = make_daemon(forwarder=fwd, panes=lambda: [PaneInfo(5, True, 0, None, 501, 2)])
    d.monitor_panes_once()
    fwd.acked_ids.update(line["event_id"] for line in spool_lines()
                         if line["type"] == "wm.ended")
    d.monitor_panes_once()
    handoff.stage(5, 2, "claude", str(uuid4()), str(tmp_path), None, NOW)
    d.monitor_panes_once()
    assert handoff.read(5) is not None


def test_a_resume_whose_hand_started_claude_was_not_stopped_relists_external_rows():
    # core puts the row back as a live external one: the tracker must take its generation
    calls = []
    results = {"resume": CommandResult("failed", "a dialog is open in the terminal",
                                       {"external_stopped": False})}
    d = make_daemon(external=FakeExternal(log=calls),
                    handlers={"resume": lambda args: results["resume"]})
    d.heartbeat_once()
    assert calls == [("recheck",)]                           # the startup one
    d._run_command({"id": "c1", "type": "resume", "session_id": 7, "args": {}})
    d.heartbeat_once()
    assert calls == [("recheck",), ("recheck",)]
    results["resume"] = CommandResult("done", None, {"external_stopped": True})
    d._run_command({"id": "c2", "type": "resume", "session_id": 7, "args": {}})
    d.heartbeat_once()
    assert calls == [("recheck",), ("recheck",)]


def test_external_rows_are_listed_again_every_minute_with_nothing_tracked(agent_env):
    # a row put back after a Continue in panel may hold a pid no one tracks any more
    clock = Clock()
    calls = []
    d = make_daemon(external=FakeExternal(log=calls), monotonic=clock)
    fresh(d)
    d.alive_once()
    assert calls == [("recheck",)]
    clock.t += 59
    d.alive_once()
    assert calls == [("recheck",)]                       # not due
    clock.t += 1
    d.alive_once()
    assert calls == [("recheck",)] * 2


def test_a_failed_external_relist_waits_for_the_next_minute_and_keeps_the_agent_alive(agent_env):
    clock = Clock()
    calls = []
    d = make_daemon(external=FakeExternal(log=calls, failures=1), monotonic=clock)
    fresh(d)
    assert d.alive_once() is True                        # raised CoreUnreachable inside
    clock.t += 30
    d.alive_once()
    assert calls == [("recheck",)]
    clock.t += 30
    d.alive_once()
    assert calls == [("recheck",)] * 2
