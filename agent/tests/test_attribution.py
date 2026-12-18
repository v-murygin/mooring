"""Attribution: which session an event belongs to, decided on the agent before forwarding."""
import logging
import threading
import time
import uuid
from datetime import UTC, datetime

import pytest

from tests.test_external import FakeClient
from wm_agent.attribution import Attributor
from wm_agent.external import ExternalTracker
from wm_agent.http import CoreUnreachable
from wm_agent.session_map import Entry, SessionMap

NOW = datetime(2026, 11, 20, 12, 0, tzinfo=UTC)
T = datetime(2026, 11, 20, 11, 0, tzinfo=UTC)
SESSIONS = "/api/machine/sessions"


def entry(session_id, pane_pid, **over):
    fields = {"session_id": session_id, "generation": 0, "pane_pid": pane_pid,
              "origin": "platform", "started_at": NOW, "prompted": True, "identified": False,
              "agent_session_id": "c-0", "transcript_path": None, "agent": "claude"}
    return Entry(**(fields | over))


def record(event_type="Stop", *, wm_session_id=None, agent_pid=2000, agent_pid_start=T,
           agent_session_id="c-1", fields=None, session_id=None, generation=None):
    return {"v": 1, "event_id": str(uuid.uuid4()), "at": NOW.isoformat(), "type": event_type,
            "agent_session_id": agent_session_id, "cwd": "/w/proj", "agent_pid": agent_pid,
            "agent_pid_start": agent_pid_start.isoformat() if agent_pid_start else None,
            "wm_session_id": wm_session_id, "session_id": session_id,
            "generation": generation, "fields": fields or {}}


@pytest.fixture
def setup(tmp_path):
    client = FakeClient(default={SESSIONS: {"session_id": 77, "generation": 0,
                                            "attached": False}})
    smap = SessionMap()
    external = ExternalTracker(client, spool_dir=tmp_path / "spool")
    return client, smap, external, Attributor(client, smap, external)


def test_a_nested_claude_with_inherited_wm_session_id_becomes_external(setup):   # revert-proof
    client, smap, _, attr = setup
    smap.put(entry(42, pane_pid=1000))
    item = attr.attribute(record(wm_session_id=42, agent_pid=2000, agent_pid_start=T))
    assert item["session_id"] == 77                     # the id core returned for the registration
    assert item["generation"] == 0
    registered = client.posted(SESSIONS)
    assert len(registered) == 1 and registered[0]["origin"] == "external"
    assert (registered[0]["agent_pid"], registered[0]["agent_pid_start"]) == (2000, T.isoformat())
    assert smap.get(42).identified is False


def test_an_event_from_the_pane_pid_counts_as_the_session(setup):
    client, smap, _, attr = setup
    smap.put(entry(42, pane_pid=1000, generation=3))
    rec = record("SessionStart", wm_session_id=42, agent_pid=1000, agent_session_id="c-new",
                 fields={"source": "startup", "transcript_path": "/t/new.jsonl"})
    item = attr.attribute(rec)
    assert item == {"event_id": rec["event_id"], "session_id": 42, "generation": 3,
                    "type": "SessionStart", "at": rec["at"], "agent_session_id": "c-new",
                    "fields": rec["fields"]}
    mapped = smap.get(42)
    assert mapped.identified is True
    assert (mapped.agent_session_id, mapped.transcript_path) == ("c-new", "/t/new.jsonl")
    assert client.calls == []


def test_an_event_from_the_agent_pid_under_a_bridge_counts_as_the_session(setup):
    # `mooring ask` inside a bridged session: its claude is the bridge's child, not the pane
    client, smap, _, attr = setup
    smap.put(entry(42, pane_pid=1000, agent_pid=1001, generation=2))
    item = attr.attribute(record("wm.ask", wm_session_id=42, agent_pid=1001))
    assert (item["session_id"], item["generation"]) == (42, 2)
    assert client.calls == []


class ParentProcs:
    """`procs` with a parent table: pid -> parent pid."""

    def __init__(self, parents):
        self.parents = parents

    def parent(self, pid):
        return self.parents.get(pid)


def test_an_event_from_the_agents_child_counts_as_the_session(setup):
    # `mooring ask` under `cswap run -- claude`: the bridge's child is cswap, claude its child
    client, smap, external, _ = setup
    attr = Attributor(client, smap, external, procs_mod=ParentProcs({1002: 1001}))
    smap.put(entry(42, pane_pid=1000, agent_pid=1001, generation=2))
    item = attr.attribute(record("wm.ask", wm_session_id=42, agent_pid=1002))
    assert (item["session_id"], item["generation"]) == (42, 2)
    assert client.calls == []


def test_a_nested_claude_or_an_unknown_process_is_not_the_session(setup):
    # a `claude -p` that the session's claude runs through its shell: 1001 cswap, 1002 claude,
    # 1003 the shell, 1004 the nested claude, all in one process group
    client, smap, external, _ = setup
    attr = Attributor(client, smap, external,
                      procs_mod=ParentProcs({1002: 1001, 1003: 1002, 1004: 1003, 2000: 3000}))
    smap.put(entry(42, pane_pid=1000, agent_pid=1001))
    assert attr.attribute(record(wm_session_id=42, agent_pid=1004))["session_id"] == 77
    assert attr.attribute(record(wm_session_id=42, agent_pid=2000))["session_id"] == 77
    assert attr.attribute(record(wm_session_id=42, agent_pid=2001))["session_id"] == 77


def test_a_record_waits_out_a_start_in_flight_before_going_external(setup):
    client, smap, _, attr = setup
    smap.put(entry(42, pane_pid=900, generation=1))       # the previous generation's pane
    out = []
    with smap.lock_for(42):                              # a resume holds it until its put
        worker = threading.Thread(
            target=lambda: out.append(attr.attribute(record(wm_session_id=42, agent_pid=1000))))
        worker.start()
        time.sleep(0.2)
        assert out == []
        smap.put(entry(42, pane_pid=1000, generation=2))
    worker.join(timeout=5)
    assert out[0]["session_id"] == 42 and out[0]["generation"] == 2
    assert client.calls == []


def test_an_agent_written_record_keeps_its_session(setup):
    client, _, _, attr = setup
    item = attr.attribute(record("wm.ended", agent_pid=None, agent_pid_start=None,
                                 session_id=9, generation=None, fields={"pid_gone": True}))
    assert (item["session_id"], item["generation"]) == (9, 0)
    item = attr.attribute(record("wm.startup_timeout", session_id=9, generation=4))
    assert (item["session_id"], item["generation"]) == (9, 4)
    assert client.calls == []


def test_a_record_without_a_pid_identity_is_skipped(setup):
    client, _, _, attr = setup
    assert attr.attribute(record(agent_pid=None)) is None
    assert attr.attribute(record(agent_pid_start=None)) is None
    assert client.calls == []


def test_session_start_from_a_known_pid_rekeys_not_registers(setup):
    client, _, external, attr = setup
    first = attr.attribute(record("UserPromptSubmit", agent_session_id="c-1",
                                  fields={"transcript_path": "/t/one.jsonl"}))
    second = attr.attribute(record("SessionStart", agent_session_id="c-2",
                                   fields={"source": "clear", "transcript_path": "/t/two.jsonl"}))
    assert len(client.posted(SESSIONS)) == 1
    assert first["session_id"] == second["session_id"] == 77
    assert (first["agent_session_id"], second["agent_session_id"]) == ("c-1", "c-2")
    assert external.transcript_path(77) == "/t/two.jsonl"


def test_a_later_event_corrects_the_transcript_path(setup):
    _, smap, external, attr = setup
    attr.attribute(record("SessionStart", fields={"source": "resume", "transcript_path": "/A"}))
    assert external.transcript_path(77) == "/A"
    attr.attribute(record("Stop", fields={"transcript_path": "/B"}))
    assert external.transcript_path(77) == "/B"

    smap.put(entry(42, pane_pid=1000))
    attr.attribute(record("SessionStart", wm_session_id=42, agent_pid=1000,
                          fields={"source": "resume", "transcript_path": "/A"}))
    assert smap.get(42).transcript_path == "/A"
    attr.attribute(record("Stop", wm_session_id=42, agent_pid=1000,
                          fields={"transcript_path": "/B"}))
    assert smap.get(42).transcript_path == "/B"


def test_registration_that_cannot_reach_core_raises_and_registers_later(setup):
    client, _, external, attr = setup
    client.script(SESSIONS, [CoreUnreachable("URLError"), 503])
    with pytest.raises(CoreUnreachable):
        attr.attribute(record())
    with pytest.raises(CoreUnreachable):
        attr.attribute(record())
    assert external.lookup(2000, T) is None
    assert attr.attribute(record())["session_id"] == 77
    assert external.lookup(2000, T) == (77, 0)


def test_a_registration_core_refuses_skips_the_record(setup):
    client, _, external, attr = setup
    client.script(SESSIONS, [(400, {"detail": "agent_session_id is required"})])
    assert attr.attribute(record(agent_session_id=None)) is None
    assert external.lookup(2000, T) is None


def test_a_register_answer_without_a_generation_skips_the_record(setup, caplog):
    client, _, external, attr = setup
    client.script(SESSIONS, [(200, {"session_id": 77}),
                             (200, {"session_id": 77, "generation": "1", "attached": False})])
    caplog.set_level(logging.WARNING, logger="wm-agent.attribution")
    assert attr.attribute(record()) is None
    assert attr.attribute(record()) is None
    assert external.lookup(2000, T) is None
    # a 2xx answer that lacks the ids is malformed, not a refusal
    lines = [r.getMessage() for r in caplog.records]
    assert lines and all(line.startswith("external registration answer malformed")
                         for line in lines)
    assert not any("refused" in line for line in lines)


def test_attached_registration_uses_generation_and_calls_back(tmp_path):
    # core gave a handed-off row its next generation: the run continues that row
    client = FakeClient(default={SESSIONS: {"session_id": 7, "generation": 3, "attached": True}})
    external = ExternalTracker(client, spool_dir=tmp_path / "spool")
    attached = []
    attr = Attributor(client, SessionMap(), external, on_attached=attached.append)

    first = attr.attribute(record("SessionStart", fields={"source": "resume"}))
    later = attr.attribute(record("Stop"))

    assert (first["session_id"], first["generation"]) == (7, 3)
    assert (later["session_id"], later["generation"]) == (7, 3)
    assert attached == [7]
    assert len(client.posted(SESSIONS)) == 1
    assert external.lookup(2000, T) == (7, 3)


def test_a_new_registration_does_not_call_back(tmp_path):
    client = FakeClient(default={SESSIONS: {"session_id": 8, "generation": 0, "attached": False}})
    attached = []
    attr = Attributor(client, SessionMap(), ExternalTracker(client, spool_dir=tmp_path / "s"),
                      on_attached=attached.append)
    assert attr.attribute(record())["generation"] == 0
    assert attached == []
