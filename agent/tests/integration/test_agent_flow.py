"""End to end: the assembled agent against a real core, Postgres and tmux, driven by a
fake `claude` whose hooks go through `wm hook` and the fast-path script."""
import json
import logging
import os
import signal
import time
import uuid
from collections import Counter
from pathlib import Path

import pytest

from tests.integration.conftest import sql
from wm_agent import assemble, fuse, paths
from wm_agent.claude_paths import transcript_for
from wm_agent.config import Credentials, save_credentials
from wm_agent.http import CoreClient

FIXTURES = Path(__file__).resolve().parents[1] / "fixtures" / "hooks"
SENTINEL = "TRANSCRIPT-SENTINEL-41c9"
START = {"model": "opus", "effort": "high", "permission_mode": "auto", "prompt": "hello",
         "title": "it"}


# --- helpers ------------------------------------------------------------------------------

def wait_for(predicate, timeout: float, what: str):
    deadline = time.monotonic() + timeout
    while True:
        value = predicate()
        if value:
            return value
        if time.monotonic() > deadline:
            raise AssertionError(f"{what}: not within {timeout} s")
        time.sleep(0.1)


def session_of(owner, sid: int) -> dict:
    return owner.get(f"/api/sessions/{sid}")


def wait_state(owner, sid: int, state: str, kind: str | None = None, timeout: float = 20):
    last = {}

    def reached():
        nonlocal last
        last = session_of(owner, sid)
        session = last["session"]
        if session["state"] == state and (kind is None or session["needs_input_kind"] == kind):
            return session
        return None

    try:
        return wait_for(reached, timeout, f"session {sid} -> {state}/{kind}")
    except AssertionError:
        session = last.get("session", {})
        seen = [e["type"] for e in last.get("events", [])]
        raise AssertionError(f"session {sid} is {session.get('state')}/"
                             f"{session.get('needs_input_kind')}, wanted {state}/{kind}; "
                             f"events {seen}") from None


def pane_pid_of(owner, sid: int) -> int:
    return wait_for(lambda: session_of(owner, sid)["session"]["pane_pid"], 20,
                    f"pane pid of {sid}")


def start_session(owner, paired, work, **extra) -> int:
    body = {"machine_id": paired.machine_id, "cwd": str(work), **START, **extra}
    return owner.post("/api/sessions", body)["session_id"]


def fixture(name: str) -> dict:
    """A recorded hook payload, as the hook received it."""
    return json.loads(next(FIXTURES.glob(f"{name}-*.json")).read_text())


def spooled(pid: int) -> list[dict]:
    """Every spool line whose `claude_pid` is `pid`, in spool order."""
    lines = []
    for path in sorted(paths.spool_dir().glob("*.jsonl")):
        for raw in path.read_text().splitlines():
            record = json.loads(raw)
            if record.get("claude_pid") == pid:
                lines.append(record)
    return lines


def recorded_events(sid: int) -> list[dict]:
    return sql("SELECT event_id::text AS event_id, type FROM session_events "
               "WHERE session_id = %s AND type NOT LIKE 'core.%%' ORDER BY id", [sid])


def fake_log(fake_claude, pid: int) -> list[dict]:
    lines = [json.loads(raw) for raw in fake_claude.log.read_text().splitlines() if raw]
    return [line for line in lines if line["pid"] == pid]


def wait_hook_done(fake_claude, pid: int, step: int) -> dict:
    def done():
        return next((e for e in fake_log(fake_claude, pid) if e["step"] == step), None)
    return wait_for(done, 20, f"fake claude {pid} step {step}")


def gated(steps: list[dict], gate_dir: Path, tag: str) -> list[dict]:
    """The steps with a gate file before each one after the first."""
    out = []
    for index, step in enumerate(steps):
        if index:
            out.append({"wait_for": str(gate_dir / f"gate-{tag}-{index}")})
        out.append(step)
    return out


def hook_step_index(index: int) -> int:
    """The scenario index of hook `index` in a `gated` list."""
    return 0 if index == 0 else 2 * index


def wait_forwarded(pid: int, sid: int) -> None:
    """Every spool line of `pid` has reached core's `session_events` for `sid`."""
    def caught_up():
        return len(recorded_events(sid)) == len(spooled(pid))
    wait_for(caught_up, 20, f"spool of {pid} forwarded to session {sid}")


def needs_input_rows(rows: list[dict], sid: int) -> list[dict]:
    """The session's rows but the note that the panel started it (remote_action)."""
    return [r for r in rows if r["session_id"] == sid and r.get("kind") != "remote_action"]


def drain_until(outbox, predicate, what: str, timeout: float = 20) -> list[dict]:
    """Drain the outbox until the rows drained so far satisfy `predicate`."""
    drained: list[dict] = []

    def satisfied():
        drained.extend(outbox())
        return predicate(drained)

    wait_for(satisfied, timeout, what)
    return drained


# --- the flows ------------------------------------------------------------------------------

def test_a_platform_session_runs_needs_input_and_ends(core_server, owner, paired, real_tmux,
                                                      agent, work, scenario, outbox,
                                                      fake_claude):
    agent()
    scenario([
        {"hook": "SessionStart", "payload": {"source": "startup"}},
        {"hook": "PermissionRequest", "payload": {"tool_name": "Bash",
                                                  "tool_input": {"command": "ls"}}},
        {"hook": "Notification", "payload": {"notification_type": "permission_prompt",
                                             "message": "Claude needs your permission"}},
        {"wait_for": str(work / "allow")},
        {"hook": "PostToolUse", "payload": {"tool_name": "Bash", "tool_input": {"command": "ls"},
                                            "tool_response": {}}},
        {"hook": "Stop", "payload": {}},
    ])
    sid = start_session(owner, paired, work)
    wait_state(owner, sid, "needs_input", kind="permission", timeout=20)
    drained = drain_until(outbox, lambda rows: needs_input_rows(rows, sid),
                          "the needs-input row")
    assert [r["title"] for r in needs_input_rows(drained, sid)] == ["⏸️ Needs your OK · it"]
    (work / "allow").touch()
    wait_state(owner, sid, "idle", timeout=20)
    seen = [e["type"] for e in session_of(owner, sid)["events"]]
    assert (seen.index("SessionStart") < seen.index("PermissionRequest")
            < seen.index("PostToolUse") < seen.index("Stop"))
    pane_pid = pane_pid_of(owner, sid)
    hooks = [e for e in fake_log(fake_claude, pane_pid) if e["kind"] == "hook"]
    assert [(e["event"], e["rc"], e["out"], e["err"]) for e in hooks] == [
        (event, 0, 0, 0) for event in
        ("SessionStart", "PermissionRequest", "Notification", "PostToolUse", "Stop")]
    os.kill(pane_pid, signal.SIGKILL)
    session = wait_state(owner, sid, "ended", timeout=20)
    assert session["end_reason"] == "crashed"
    assert session["exit_status"] == 128 + signal.SIGKILL
    failed = needs_input_rows(outbox(), sid)
    assert [r["title"] for r in failed] == ["❌ Crashed · it"]     # exactly one


def test_an_external_claude_is_registered_and_ended_after_an_agent_restart(
        core_server, owner, paired, real_tmux, agent, work, scenario, spawn_claude, outbox):
    steps = scenario([{"hook": "SessionStart", "payload": {"source": "startup"}}],
                     name="external")
    first = agent()
    proc = spawn_claude(steps, str(uuid.uuid4()))

    def registered():
        rows = owner.get("/api/sessions?view=all&origin=external")["sessions"]
        return [r for r in rows if r["claude_pid"] == proc.pid]

    rows = wait_for(registered, 20, "the external row")
    assert len(rows) == 1 and rows[0]["origin"] == "external"
    sid = rows[0]["id"]
    wait_forwarded(proc.pid, sid)
    first.stop()
    proc.kill()
    proc.wait()
    agent()
    session = wait_state(owner, sid, "ended", timeout=10)
    assert session["end_reason"] == "exited"
    assert needs_input_rows(outbox(), sid) == []                       # externals get no "failed"


def test_the_agent_restarts_without_losing_or_repeating_events(
        core_server, owner, paired, real_tmux, agent, work, scenario, spawn_claude,
        fake_claude, monkeypatch):
    batches: list[list[str]] = []
    original = CoreClient.request

    def recording(self, method, path, body=None, **kwargs):
        status, answer = original(self, method, path, body, **kwargs)
        if path == "/api/machine/events" and 200 <= status < 300:
            batches.append([item["event_id"] for item in body["events"]])
        return status, answer

    monkeypatch.setattr(CoreClient, "request", recording)
    steps = [{"hook": "SessionStart", "payload": {"source": "startup"}}]
    for _ in range(29):
        steps += [{"sleep": 0.1},
                  {"hook": "Notification", "payload": {"notification_type": "idle_prompt",
                                                       "message": "waiting"}}]
    first = agent()
    proc = spawn_claude(scenario(steps, name="burst"), str(uuid.uuid4()))
    wait_for(lambda: len(spooled(proc.pid)) >= 5 and batches, 30, "5 spooled, 1 posted")
    first.stop()
    by_first = len(batches)
    second = agent()
    wait_for(lambda: len(spooled(proc.pid)) >= 15 and len(batches) > by_first, 30,
             "15 spooled, 1 more posted")
    second.stop()
    agent()
    wait_hook_done(fake_claude, proc.pid, len(steps) - 1)
    ids = [r["event_id"] for r in spooled(proc.pid)]
    assert len(ids) == 30
    sid = sql("SELECT id FROM sessions WHERE claude_pid = %s", [proc.pid])[0]["id"]
    wait_forwarded(proc.pid, sid)
    posted = Counter(event_id for batch in batches for event_id in batch)
    assert set(posted) == set(ids)
    assert [event_id for event_id, n in posted.items() if n > 1] == []
    assert len(recorded_events(sid)) == 30


@pytest.fixture
def restore_root_logging():
    root = logging.getLogger()
    handlers, level = list(root.handlers), root.level
    yield
    for handler in root.handlers[:]:
        if handler not in handlers:
            root.removeHandler(handler)
            handler.close()
    root.setLevel(level)


def test_wm_agent_main_honours_the_fuse(monkeypatch, caplog, restore_root_logging):
    def no_build(*args, **kwargs):
        raise AssertionError("build ran")

    monkeypatch.setattr(assemble, "build", no_build)
    crashloop = fuse.crashloop_path()
    crashloop.parent.mkdir(parents=True, exist_ok=True)
    crashloop.write_text("tripped\n")
    assert assemble.main([]) == 0
    assert not fuse.starts_path().exists()            # a tripped fuse records no start
    crashloop.unlink()
    with caplog.at_level(logging.INFO):
        assert assemble.main([]) == 0
    assert assemble.NOT_PAIRED in caplog.text
    assert len(json.loads(fuse.starts_path().read_text())) == 1
    assert (paths.state_dir() / "agent.log").exists()


def test_a_component_import_failure_exits_non_zero_after_the_fuse_counted_it(
        monkeypatch, restore_root_logging):
    def broken(*args, **kwargs):
        raise ImportError("a component is broken")

    save_credentials(Credentials("http://127.0.0.1:9", 1, "t"))
    monkeypatch.setattr(assemble, "build", broken)
    with pytest.raises(ImportError):
        assemble.main([])
    assert len(json.loads(fuse.starts_path().read_text())) == 1


# --- the recorded payloads ------------------------------------------------------------------

# (fixture, the session's state and needs-input kind after it, the notification texts it
# adds, whether the event reaches core). Expectations from `docs/reference/claude-code.md`. A
# PostToolUse with no open marker never reaches core: the fast path drops it.
RECORDED_SEQUENCES = {
    "bash-permission": [
        ("01", "running", None, [], True),
        ("07", "needs_input", "permission", [], True),
        ("18", "needs_input", "permission", ["Claude wants to use Bash."], True),
        ("21", "running", None, [], True),
    ],
    "ask-user-question": [
        ("01", "running", None, [], True),
        ("10", "needs_input", "question", [], True),
        ("11", "needs_input", "question", [], True),
        ("18", "needs_input", "question", ["Which color do you prefer?"], True),
        ("54", "running", None, [], True),
    ],
    "elicitation": [
        ("01", "running", None, [], True),
        ("35", "needs_input", "permission", [], True),
        ("18", "needs_input", "permission", ["Claude wants to use mcp__probe__ask_flag."], True),
        ("36", "needs_input", "elicitation", ["Confirm?"], True),
        ("37", "needs_input", "elicitation", [], True),
        ("38", "running", None, [], True),
        ("39", "running", None, [], True),
        ("40", "running", None, [], True),
    ],
    "stop-with-a-background-subagent": [
        ("01", "running", None, [], True),
        ("44", "running", None, [], False),
        ("46", "running", None, [], True),
        ("48", "running", None, [], False),
        ("52", "running", None, [], True),
        ("03", "idle", None, [], True),
    ],
}


@pytest.mark.parametrize("name", list(RECORDED_SEQUENCES))
def test_recorded_payloads_drive_the_recorded_states(
        name, core_server, owner, paired, real_tmux, agent, work, scenario, outbox,
        fake_claude):
    sequence = RECORDED_SEQUENCES[name]
    hooks = [{"hook": fixture(f)["hook_event_name"], "payload": fixture(f)}
             for f, *_ in sequence]
    scenario(gated(hooks, work, name))
    agent()
    sid = start_session(owner, paired, work)
    pane_pid = pane_pid_of(owner, sid)
    for index, (number, state, kind, texts, reaches_core) in enumerate(sequence):
        # The first hook is not gated: it may have fired before the pane pid was known.
        before = len(spooled(pane_pid)) if index else 0
        if index:
            (work / f"gate-{name}-{index}").touch()
        done = wait_hook_done(fake_claude, pane_pid, hook_step_index(index))
        assert (done["rc"], done["out"], done["err"]) == (0, 0, 0), (number, done)
        assert len(spooled(pane_pid)) == before + reaches_core, number
        wait_forwarded(pane_pid, sid)
        if reaches_core:
            assert recorded_events(sid)[-1]["type"] == fixture(number)["hook_event_name"]
        session = session_of(owner, sid)["session"]
        assert (session["state"], session["needs_input_kind"]) == (state, kind), number
        assert [r["text"] or r["quote"] for r in needs_input_rows(outbox(), sid)] == texts, number


# --- spool markers against core markers -----------------------------------------------------

def _subagent(payload: dict) -> dict:
    agent_fields = fixture("47")
    return {**payload, "agent_id": agent_fields["agent_id"],
            "agent_type": agent_fields["agent_type"]}


def _marker_hooks() -> list[dict]:
    return [fixture("01"),
            fixture("07"), fixture("18"), fixture("21"),             # permission
            fixture("10"), fixture("18"), fixture("54"),             # question
            fixture("18"), fixture("25"),                            # notify, then idle_prompt
            _subagent(fixture("10")), fixture("46"),                 # subagent question, Stop
            _subagent(fixture("54"))]


def _spool_kinds(pid: int) -> set[str]:
    return {p.name.split(".")[2] for p in paths.spool_dir().glob(f"{pid}.waiting.*")}


def test_spool_markers_track_core_markers(core_server, owner, paired, real_tmux, agent, work,
                                          scenario, fake_claude):
    hooks = _marker_hooks()
    steps = [{"hook": p["hook_event_name"], "payload": p} for p in hooks]
    scenario(gated(steps, work, "markers"))
    agent()
    sid = start_session(owner, paired, work)
    pane_pid = pane_pid_of(owner, sid)
    open_kinds_seen = []
    for index, payload in enumerate(hooks):
        if index:
            (work / f"gate-markers-{index}").touch()
        wait_hook_done(fake_claude, pane_pid, hook_step_index(index))
        wait_forwarded(pane_pid, sid)
        markers = session_of(owner, sid)["session"]["markers"]
        open_kinds = sorted({m["kind"] for m in markers} & {"permission", "question"})
        open_kinds_seen.append(open_kinds)
        for kind in open_kinds:
            assert list(paths.spool_dir().glob(f"{pane_pid}.waiting.{kind}.*")), (
                index, payload["hook_event_name"], kind)
    # The subagent's question outlived the main agent's Stop with a background task.
    assert open_kinds_seen[10] == ["question"]
    assert open_kinds_seen[-1] == []
    assert session_of(owner, sid)["session"]["markers"] == []
    assert list(paths.spool_dir().glob(f"{pane_pid}.waiting.*")) == []


def test_every_spool_marker_has_an_open_core_marker(core_server, owner, paired, real_tmux,
                                                    agent, work, scenario, fake_claude):
    """The reverse of the test above: a spool marker core no longer holds would refuse every
    reply and panel message as "a dialog is open". A notify marker announces a dialog core
    holds under its own kind, so it needs any open dialog marker."""
    hooks = _marker_hooks() + [
        fixture("07"), fixture("18"), fixture("41"),                 # /clear: SessionEnd
        fixture("10"), fixture("18"), fixture("42"),                 # /clear: SessionStart
    ]
    steps = [{"hook": p["hook_event_name"], "payload": p} for p in hooks]
    scenario(gated(steps, work, "reverse"))
    agent()
    sid = start_session(owner, paired, work)
    pane_pid = pane_pid_of(owner, sid)
    seen = []
    for index, payload in enumerate(hooks):
        if index:
            (work / f"gate-reverse-{index}").touch()
        wait_hook_done(fake_claude, pane_pid, hook_step_index(index))
        wait_forwarded(pane_pid, sid)
        core_kinds = {m["kind"] for m in session_of(owner, sid)["session"]["markers"]}
        spool_kinds = _spool_kinds(pane_pid)
        seen.append(sorted(spool_kinds))
        where = (index, payload["hook_event_name"], sorted(spool_kinds), sorted(core_kinds))
        for kind in spool_kinds:
            if kind == "notify":
                assert core_kinds & {"permission", "question", "elicitation", "notify"}, where
            else:
                assert kind in core_kinds, where
    # both /clear events left a dialog open in the spool before them and none after
    assert seen[-5:] == [["notify", "permission"], [], ["question"], ["notify", "question"], []]
    assert session_of(owner, sid)["session"]["markers"] == []


# --- transcript text --------------------------------------------------------------------------

def test_no_transcript_text_reaches_core(core_server, owner, paired, real_tmux, agent, work,
                                         scenario, fake_claude):
    lines = [
        json.dumps({"type": "user", "cwd": str(work),
                    "message": {"role": "user", "content": f"{SENTINEL} first prompt"}}),
        json.dumps({"type": "assistant", "cwd": str(work),
                    "message": {"role": "assistant",
                                "content": [{"type": "text", "text": f"{SENTINEL} reply"}]}}),
        json.dumps({"type": "last-prompt", "lastPrompt": f"{SENTINEL} first prompt"}),
    ]
    scenario([
        {"transcript": lines},
        {"hook": "SessionStart", "payload": {"source": "startup"}},
        {"hook": "Notification", "payload": {"notification_type": "permission_prompt",
                                             "message": "Claude needs your permission"}},
        {"hook": "UserPromptSubmit", "payload": {"prompt": f"{SENTINEL} typed"}},
        {"hook": "Stop", "payload": {"background_tasks": [],
                                     "last_assistant_message": f"{SENTINEL} reply"}},
    ])
    first = agent()
    sid = start_session(owner, paired, work, prompt="a different start prompt")
    pane_pid = pane_pid_of(owner, sid)
    wait_hook_done(fake_claude, pane_pid, 4)
    wait_state(owner, sid, "idle", timeout=20)
    wait_forwarded(pane_pid, sid)
    session = session_of(owner, sid)["session"]
    assert SENTINEL in transcript_for(str(work), session["claude_session_id"]).read_text()
    first.stop()
    # A fresh agent reads the folders and accounts again at its first beats.
    agent()
    beats = sql("SELECT last_seen_at FROM machines WHERE id = %s", [paired.machine_id])
    wait_for(lambda: sql("SELECT last_seen_at FROM machines WHERE id = %s",
                         [paired.machine_id]) != beats, 10, "a heartbeat")
    time.sleep(3)
    for table in ("sessions", "session_events", "machines", "notifications"):
        rows = sql(f"SELECT row_to_json(t)::text AS row FROM {table} t")
        assert rows, table
        assert not [r for r in rows if SENTINEL in r["row"]], table


def test_panel_ws_url():
    assert assemble.panel_ws_url("https://agents.example.org") == \
        "wss://agents.example.org/ws/agent"
    assert assemble.panel_ws_url("http://127.0.0.1:58129") == "ws://127.0.0.1:58129/ws/agent"
    assert assemble.panel_ws_url("https://agents.example.org/") == \
        "wss://agents.example.org/ws/agent"
