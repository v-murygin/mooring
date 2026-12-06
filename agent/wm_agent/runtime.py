"""The runtime: each platform session's adapter, connected to the session's bridge.

One thread owns every session. It selects over each session's `BridgeClient` and a wake socket;
`attach`, `on_frame` and `stop` only queue work for it, so the claim loop and the channel thread
never wait on a bridge. A session's adapter is its entry's agent's (`adapters.registry`); an
entry whose agent the registry does not know gets none, and its start is told `gone`.

- A line from the bridge goes through the adapter. Its events go to the spool as records
  `{v, event_id, at, type, session_id, generation, agent_session_id, fields}`, and the line's
  sequence number is acknowledged only after the append returned. Event ids are
  `uuid5(EVENT_NAMESPACE, "<session>-<generation>-<seq>-<n>")`, `n` the event's index among the
  line's, so a replay after a restart writes the same ids and core drops the copies. Events a
  frame makes (a prompt's `agent.turn_started`, a decide's `agent.resolved`) have no line and
  are written once, with a random id.
- The acknowledgement holds back what a runtime that starts again needs to see: always the last
  line, every line of a turn from its first to its `result`, the line of a request the agent
  waits on, and every line until the agent answered `initialize`. The replay after a restart
  then holds the running turn and its requests, and it is never empty once the agent wrote a
  line, so
  the runtime knows where it ends: at the `hello`'s `next_seq - 1`. The acknowledged position
  is sent again after every connect, as an ack in flight when the connection dropped is lost.
  The `hello`'s `answered` names the requests a client already answered (`bridge.answer_id`:
  Claude's request ids, JSON-RPC ids as JSON): a replayed one is neither held nor answered
  again, for every agent. Once the agent exited, everything is acknowledged.
- A start or resume attaches `fresh`: the adapter's `initialize` and then the command's text are
  written at once (`Adapter.begin`), so the text waits in the agent's own input, which outlives
  a restart of this agent, and nowhere on disk. `attach` hands back a `FirstWrite`: `written`
  once both reached the bridge, `gone` when the agent exited or its pane went first; the command
  fails the start only when neither comes in time and the pane lives. `agent.identified` and
  then the text's `agent.turn_started` go out with the agent's answer to `initialize`.
- A session found running when the agent starts is adopted (`Adapter.adopt`), as not
  identified until the replay shows otherwise. An adoption that knows the session identified
  writes a fresh `initialize` (its answer gives the commands, the models and the usage, and no
  second `agent.identified`) (with the pane's prompt flag, owing the start's
  `agent.turn_started` as after `begin`): a replay that starts past the first line means the
  last runtime saw the agent's answer (it holds every line back until then); otherwise the answer is
  in the replay, or still to come. A session whose replay ended with no answer is marked not
  identified, so the startup check still fires. The replay goes through the adapter as replayed
  lines until its end; a turn already running there is the start's text's or a later one's.
- A `prompt`, `decide`, `interrupt`, `mode` or `model` frame is acked `busy` while the bridge
  is not connected, while an adopted session's replay has not ended, and (a prompt, a mode or a
  model) until the agent answered `initialize`. A `mode` outside the agent's modes is refused
  `bad_mode` and one in the Mac's `forbidden_modes` `forbidden`; a `model` outside the agent's catalog entry
  `unknown_model`, and an `effort` outside that model's efforts there `bad_effort`; none of
  these writes anything. A model frame passes its effort, or None, to `Adapter.set_model`.
  Otherwise the adapter answers it, and an `ok` ack goes out only once the line it wrote reached the bridge (a mode or model: once the
  agent answered); a line still unwritten when the agent exits or the pane goes is acked
  `stale`, and so is a mode or model the agent has not answered then, or when the adapter is made again.
- A spool append that fails leaves the adapter ahead of what the spool has, so the adapter is
  made again by adoption and the bridge replays from the last acknowledged line: the same lines
  make the same events, none twice.
- A dropped connection is tried again after 0.5, 1, 2 and then every 5 s while the session's pane
  lives as the same generation; once it is gone or dead, the session is let go.
- A frame for a session the runtime does not run (an external session, an unknown id, a session
  that ended) is acked `not_mapped`; nothing else guards external sessions from these frames.
- `Entry.identified` becomes True once the agent answers `initialize`, and `Entry.agent_pid` and
  `Entry.agent_start` are the bridge's child, from its `hello`.
- An adapter gets the catalog's models table, so a model id the agent reports maps to its
  value before the agent answers `initialize`; `commands` reads a live session's slash commands.
- The chat item updates and facts an adapter makes go to `publish` (the chat service), after
  the events of the same line are spooled, so a line whose append failed publishes its items
  again from the replay, with the same ids. An update of a live line with no time gets the
  runtime's clock: a `started` one its `started_at`, a `completed` one that sets a `status` its
  `ended_at`; a replayed line's updates get none, so the times they had stay. Items
  and facts never enter a spool record. `runs` says whether the runtime runs a session, so the
  chat follows it from here instead of from its transcript.
- The conversation's title goes to the spool as `agent.title` `{title}`, with a random id, after
  the line's events, whenever it differs from the last one sent for the session: the adapter's
  `title` fact when the line set one (Codex, ACP), else, for Claude after a line that ended a
  turn, `history.claude_title` of the transcript. Never a prompt.
- `history_for` asks a running session's adapter for its history (`Adapter.history`) for the
  chat. The answer's ack never reaches a front: the read's items (`Outgoing.replay`) go to
  `publish_replay` with that ack, as they are, without the clock, its facts only where the live
  facts are unset; a read the adapter cannot make, one it refused and one still owed when the
  agent exits go there as failed. A read lost with a connection is never answered: the chat
  stops waiting for it.
- Per session, the runtime keeps the open request patches it published (the latest
  `request_id` set per item, dropped once cleared), the tool and plan items still open,
  merged from their updates and kept in memory only, and the facts it published, merged; a
  viewer that attaches later takes them from `snapshot`, an open request's item whole, so
  the command or edit asked about shows even when the history holds no item for it yet.

No line, prompt, answer or item text is logged.
"""
import json
import logging
import re
import selectors
import socket
import threading
import time
import uuid
from collections.abc import Callable
from datetime import UTC, datetime
from pathlib import Path

from wm_agent import history, spool, tmux
from wm_agent.adapters import Adapter, AgentEvent, Outgoing, registry
from wm_agent.argv import Refused
from wm_agent.bridge import BridgeClient, answer_id
from wm_agent.session_map import Entry, SessionMap

log = logging.getLogger("wm.runtime")

EVENT_NAMESPACE = uuid.UUID("5d0c2b8e-6c1f-4e0b-9a51-0b6f7d2a6c90")
FRAMES = ("prompt", "decide", "interrupt", "mode", "model")
RECONNECT_DELAYS = (0.5, 1.0, 2.0, 5.0)
# A bridge that takes longer than this to take a message is dropped and connected again.
SEND_TIMEOUT_SECONDS = 5.0
TICK_SECONDS = 1.0
SESSION_RX = re.compile(r"[0-9]{1,18}")


def event_id(session_id: int, generation: int, seq: int, n: int) -> str:
    return str(uuid.uuid5(EVENT_NAMESPACE, f"{session_id}-{generation}-{seq}-{n}"))


def _session_id(value: object) -> int | None:
    """A frame's `session`, the decimal core session id as a string, as on every channel frame."""
    if isinstance(value, str) and SESSION_RX.fullmatch(value):
        return int(value)
    return None


def _refused(ack: str, reason: str) -> dict:
    return {"t": "ack", "ack": ack, "ok": False, "reason": reason}


OPEN_KINDS = ("tool", "plan")
ENDED = ("done", "error", "cancelled")


def _keep_open(items: dict[str, dict], update: dict) -> None:
    """`update` merged into the open tool and plan items, which `snapshot` hands a later
    viewer."""
    op, item_id = update.get("op"), update.get("id")
    if op == "delta" or not isinstance(item_id, str):
        return
    if op == "started":
        if update.get("kind") not in OPEN_KINDS:
            return
        item = items[item_id] = {}
    elif item_id in items:
        item = items[item_id]
    else:
        return
    item.update({k: v for k, v in update.items() if k not in ("op", "request_id")})


def _answered_in(writes: list["_Write"]) -> list[str]:
    """The ids of the answers among `writes`, as the bridge's `hello` names them."""
    return [i for write in writes if (i := answer_id(json.loads(write.line))) is not None]


class FirstWrite:
    """What became of a fresh session's first lines: `written` once they reached the bridge,
    `gone` once Claude exited or its pane went before that."""

    def __init__(self) -> None:
        self._event = threading.Event()
        self.outcome: str | None = None

    def settle(self, outcome: str) -> None:
        if not self._event.is_set():
            self.outcome = outcome
            self._event.set()

    def wait(self, timeout: float) -> str | None:
        """The outcome, or None when there is none after `timeout` seconds."""
        self._event.wait(timeout)
        return self.outcome


class _Write:
    """A line for the bridge, the acks that go out once it is written, and what else then:
    `done` is told `written`, or `gone` for a line Claude will never read."""

    def __init__(self, line: str, acks: list[dict],
                 done: Callable[[str], None] | None) -> None:
        self.line = line
        self.acks = acks
        self.done = done


class _Known:
    """What the spool already says of a session, so a rebuilt adapter starts from it, not from
    the line whose append failed."""

    def __init__(self, identified: bool, mode: str | None, model: str | None,
                 effort: str | None, agent_session_id: str | None, prompted: bool) -> None:
        self.identified = identified
        self.mode = mode
        self.model = model
        self.effort = effort
        self.agent_session_id = agent_session_id
        # The start wrote a first prompt: an adapter still waiting for Claude's answer to
        # `initialize` owes its `agent.turn_started`.
        self.prompted = prompted

    @classmethod
    def of(cls, adapter: Adapter, prompted: bool) -> "_Known":
        return cls(adapter.identified, adapter.mode, adapter.model, adapter.effort,
                   adapter.agent_session_id, prompted)


class _Session:
    def __init__(self, entry: Entry, kind: registry.AgentKind, adapter: Adapter) -> None:
        self.session_id = entry.session_id
        self.generation = entry.generation
        self.kind = kind
        self.agent_session_id = entry.agent_session_id
        self.adapter = adapter
        self.known = _Known.of(adapter, entry.prompted)
        self.client: BridgeClient | None = None
        # The bridge's `hello` came over this connection: lines may be written.
        self.greeted = False
        self.pending: list[_Write] = []
        self.closing = False
        # The child's input was closed over this connection, after the lines that waited.
        self.close_sent = False
        self.retry_at = 0.0
        self.attempt = 0
        # The highest sequence number given to the adapter, and the highest acknowledged.
        self.processed = 0
        self.acked = 0
        # Each open request's id, to the sequence number of the line that asked it.
        self.open: dict[str, int] = {}
        # The first line of the turn that runs.
        self.turn_from: int | None = None
        self.exited = False
        # Whether the adapter has seen every line the bridge kept; an adopted adapter has not
        # until the replay ends, at `replay_end` (the hello's `next_seq - 1`) or at a gap's end.
        self.settled = False
        self.replay_end: int | None = None
        self.lost_through = 0
        # After a rebuild (`_readopt`): the first line this runtime has not taken in yet, which
        # the new adapter takes as live, so the events it never spooled go out.
        self.fresh_from: int | None = None
        # The acks of the history reads asked for the chat (`history_for`), not yet answered.
        self.history: set[str] = set()
        # The conversation's name as the last `agent.title` gave it.
        self.title_sent: str | None = None


class Runtime:
    def __init__(self, channel, session_map: SessionMap, spool_dir: Path, *, catalog,
                 forbidden_modes: tuple[str, ...] = (),
                 connect: Callable[[int], BridgeClient] = BridgeClient.connect,
                 panes: Callable[[], list[tmux.PaneInfo] | None] = tmux.list_panes,
                 monotonic: Callable[[], float] = time.monotonic,
                 publish: Callable[[int, list[dict], dict | None], None] = lambda *_: None,
                 publish_replay: Callable[[int, str, list[dict] | None, dict | None,
                                           int | None, str | None], None] = lambda *_: None
                 ) -> None:
        """`catalog` is the agents' models (`agents_probe.Catalog`): a model frame takes only
        one of them, and each adapter gets their table. `publish(session_id, updates, facts)`
        takes the chat items; it must not block. `publish_replay(session_id, ack, items, facts,
        turns, stream)` takes the answer to a history read `history_for` asked, `items` None
        when it failed; it must not block either."""
        self._catalog = catalog
        self._forbidden = tuple(forbidden_modes)
        self._channel = channel
        self._map = session_map
        self._spool_dir = spool_dir
        self._connect_fn = connect
        self._panes = panes
        self._mono = monotonic
        self._publish = publish
        self._publish_replay = publish_replay
        # Per session: the open request patches and the merged facts published, for `snapshot`.
        self._chat_lock = threading.Lock()
        self._requests: dict[int, dict[str, str]] = {}
        self._open_items: dict[int, dict[str, dict]] = {}
        self._facts: dict[int, dict] = {}
        self._sessions: dict[int, _Session] = {}
        self._ops: list[Callable[[], None]] = []
        self._lock = threading.Lock()
        self._wake_r, self._wake_w = socket.socketpair()
        self._wake_r.setblocking(False)
        self._wake_w.setblocking(False)
        self._sel = selectors.DefaultSelector()
        self._sel.register(self._wake_r, selectors.EVENT_READ, None)

    # ---- Called from other threads ----

    def attach(self, entry: Entry, *, mode: str | None = None, model: str | None = None,
               effort: str | None = None, prompt: str | None = None,
               fresh: bool = False, opening: dict | None = None) -> FirstWrite:
        """Run `entry`'s session through its bridge. `fresh` for a process a start or resume
        just opened, with the session's mode, model and effort and the first prompt, if any, and
        `opening`, how an agent that opens its conversation itself (`AgentKind.opens`) opens it:
        `{start, source, cwd}`. The handle says what became of a fresh session's `initialize`
        and prompt."""
        written = FirstWrite()
        self._queue(lambda: self._attach(entry, mode, model, effort, prompt, fresh, written,
                                         opening))
        return written

    def on_frame(self, frame: dict) -> None:
        self._queue(lambda: self._frame(frame))

    def history_for(self, session_id: int, ack: str, after: int = 0) -> None:
        """Ask the session's adapter for its history, the items of the turns after the first
        `after`; the answer goes to `publish_replay` with `ack`."""
        self._queue(lambda: self._history(session_id, ack, after))

    def stop(self, session_id: int) -> None:
        """Close the agent's input; the bridge ends the process if it does not exit."""
        self._queue(lambda: self._stop(session_id))

    def commands(self, session_id: int) -> tuple[dict, ...] | None:
        """The session's slash commands, `{name, description, argument_hint}`; None for a session
        the runtime does not run. Read without the runtime thread: the adapter replaces its tuple
        whole."""
        session = self._sessions.get(session_id)
        if session is None or session.exited:
            return None
        return session.adapter.commands

    def runs(self, session_id: int) -> bool:
        """Whether the runtime runs the session: attached and its agent not exited. Read
        without the runtime thread, a single atomic lookup."""
        session = self._sessions.get(session_id)
        return session is not None and not session.exited

    def snapshot(self, session_id: int) -> tuple[list[dict], dict]:
        """The session's open request patches and its facts as published so far, for a viewer
        that attaches after they were published. Safe from any thread."""
        with self._chat_lock:
            requests = dict(self._requests.get(session_id, {}))
            items = self._open_items.get(session_id, {})
            updates = [{"op": "started", **items[item], "request_id": request} if item in items
                       else {"op": "completed", "id": item, "request_id": request}
                       for item, request in requests.items()]
            facts = dict(self._facts.get(session_id, {}))
        return updates, facts

    def waiting(self, session_id: int) -> bool:
        """Whether the session has a request open, an approval or a question; read without the
        runtime thread, each lookup a single atomic read."""
        session = self._sessions.get(session_id)
        return session is not None and bool(session.open)

    def _queue(self, op: Callable[[], None]) -> None:
        with self._lock:
            self._ops.append(op)
        try:
            self._wake_w.send(b"x")
        except OSError:
            pass  # a full wake socket already wakes the loop

    # ---- The loop ----

    def run(self, stop: threading.Event, on_progress: Callable[[], None] | None = None) -> None:
        try:
            while not stop.is_set():
                self.step(TICK_SECONDS)
                if on_progress is not None:
                    on_progress()
        finally:
            self.close()

    def step(self, timeout: float) -> None:
        """One pass: queued work, due reconnects, then whatever the bridges sent."""
        self._run_ops()
        self._reconnect_due()
        waiting = [s.retry_at for s in self._sessions.values() if s.client is None]
        if waiting:
            timeout = max(0.0, min(timeout, min(waiting) - self._mono()))
        for key, _ in self._sel.select(timeout):
            if key.data is None:
                self._drain_wake()
            elif self._sel.get_map().get(key.fd) is key:
                self._read(key.data)
        self._run_ops()

    def close(self) -> None:
        for session in list(self._sessions.values()):
            self._drop_client(session)

    def _run_ops(self) -> None:
        with self._lock:
            ops, self._ops = self._ops, []
        for op in ops:
            try:
                op()
            except Exception:  # one bad command must not end the loop
                log.exception("runtime command raised")

    def _drain_wake(self) -> None:
        try:
            while self._wake_r.recv(4096):
                pass
        except BlockingIOError:
            pass

    # ---- Sessions ----

    def _adapter(self, kind: registry.AgentKind, session_id: int, mode: str | None,
                 model: str | None, effort: str | None,
                 agent_session_id: str | None, opening: dict | None = None) -> Adapter:
        """An adapter that opens its conversation itself gets `opening` for a fresh process;
        one it adopts was opened before, so `start` matters no more."""
        extra = dict(opening) if kind.opens and opening is not None else {}
        return kind.adapter(session_id, mode, effort=effort, model=model,
                            agent_session_id=agent_session_id,
                            models=self._catalog.table(kind.name), **extra)

    def _attach(self, entry: Entry, mode: str | None, model: str | None, effort: str | None,
                prompt: str | None, fresh: bool, written: FirstWrite,
                opening: dict | None = None) -> None:
        try:
            kind = registry.kind(entry.agent)
        except Refused:
            log.warning("session %s names no agent this Mac runs; no adapter runs it",
                        entry.session_id)
            written.settle("gone")
            return
        old = self._sessions.pop(entry.session_id, None)
        if old is not None:
            self._drop_client(old)
            # the old adapter's requests are answered to it no more
            self._exited(old)
            if not fresh and old.generation == entry.generation:
                # the same process: what the old adapter knew of it still holds
                mode, model, effort = old.known.mode, old.known.model, old.known.effort
        adapter = self._adapter(kind, entry.session_id, mode, model, effort,
                                entry.agent_session_id, opening if fresh else None)
        session = _Session(entry, kind, adapter)
        self._sessions[entry.session_id] = session
        if fresh:
            session.settled = True
            self._take(session, adapter.begin(prompt or None), done=written.settle)
        else:
            adapter.adopt(identified=False, prompted=entry.prompted)
        self._connect(session)

    def _readopt(self, session: _Session, fresh_from: int) -> None:
        """The adapter is ahead of the spool: make it again by adoption, from what the spool
        already says (`_Known`), and have the bridge replay from the last acknowledged line."""
        known = session.known
        # a mode or model the old adapter asked for is answered to it, never to the new one
        self._exited(session)
        adapter = self._adapter(session.kind, session.session_id, known.mode, known.model,
                                known.effort, known.agent_session_id)
        if session.closing:
            # the old adapter's shutdown lines went out already
            adapter.shutdown()
        again = adapter.adopt(identified=known.identified, prompted=known.prompted)
        # answers still waiting to be written go out as they are: the bridge has not seen them
        adapter.note_answered(_answered_in(session.pending))
        session.pending += [_Write(line, [], None) for line in again.lines]
        session.adapter = adapter
        session.processed = session.acked
        session.open = {}
        session.turn_from = None
        session.settled = False
        session.replay_end = None
        session.lost_through = 0
        session.fresh_from = fresh_from
        self._lost(session)

    def _connect(self, session: _Session) -> None:
        try:
            client = self._connect_fn(session.session_id)
            client.sock.settimeout(SEND_TIMEOUT_SECONDS)
        except OSError:
            self._retry_later(session)
            return
        session.client, session.greeted, session.close_sent = client, False, False
        session.attempt = 0
        # what was acknowledged over the last connection may not have arrived
        session.acked = 0
        self._sel.register(client, selectors.EVENT_READ, session)

    def _retry_later(self, session: _Session) -> None:
        delay = RECONNECT_DELAYS[min(session.attempt, len(RECONNECT_DELAYS) - 1)]
        session.attempt += 1
        session.retry_at = self._mono() + delay

    def _reconnect_due(self) -> None:
        due = [s for s in self._sessions.values()
               if s.client is None and self._mono() >= s.retry_at]
        if not due:
            return
        panes = self._panes()
        for session in due:
            if panes is None:
                self._retry_later(session)
                continue
            pane = next((p for p in panes if p.session_id == session.session_id), None)
            if pane is None or pane.dead or pane.generation != session.generation:
                log.info("session %s generation %s: pane gone, let go",
                         session.session_id, session.generation)
                self._remove(session)
            else:
                self._connect(session)

    def _lost(self, session: _Session) -> None:
        self._drop_client(session)
        if session.exited:
            self._remove(session)
        else:
            self._retry_later(session)

    def _drop_client(self, session: _Session) -> None:
        client, session.client = session.client, None
        if client is None:
            return
        try:
            self._sel.unregister(client)
        except (KeyError, ValueError):
            pass
        client.close()

    def _remove(self, session: _Session) -> None:
        self._drop_client(session)
        self._refuse_pending(session)
        self._exited(session)
        if self._sessions.get(session.session_id) is session:
            del self._sessions[session.session_id]
            with self._chat_lock:
                self._requests.pop(session.session_id, None)
                self._open_items.pop(session.session_id, None)
                self._facts.pop(session.session_id, None)

    def _exited(self, session: _Session) -> None:
        """The session's adapter is done: the acks it still owed go out `stale`, and its items'
        requests are cleared."""
        out = session.adapter.exited()
        for ack in self._answered_reads(session, out) if session.history else out.acks:
            self._channel.send_control(ack)
        if out.items:
            self._chat(session, out)

    def _refuse_pending(self, session: _Session) -> None:
        """Lines Claude will never read: their frames are acked `stale`, a start's told `gone`."""
        writes, session.pending = session.pending, []
        for write in writes:
            for ack in write.acks:
                self._channel.send_control(_refused(ack["ack"], "stale"))
            if write.done is not None:
                write.done("gone")

    def _update_entry(self, session: _Session, **fields) -> None:
        entry = self._map.get(session.session_id)
        if entry is None or entry.generation != session.generation:
            return
        if any(getattr(entry, name) != value for name, value in fields.items()):
            self._map.update(session.session_id, **fields)

    # ---- From the bridge ----

    def _read(self, session: _Session) -> None:
        try:
            messages = session.client.receive()
        except (OSError, ValueError):
            messages = None
        if messages is None:
            self._lost(session)
            return
        for message in messages:
            if session.client is None:
                return
            self._message(session, message)
        # after the hello and what came with it: an `exit` there refuses what waits instead
        self._flush(session)

    def _message(self, session: _Session, message: dict) -> None:
        if "seq" in message:
            self._line(session, message["seq"], message.get("line"))
        elif "hello" in message:
            self._hello(session, message["hello"])
        elif "gap" in message:
            lost = message["gap"].get("lost_through")
            log.warning("session %s: the bridge lost lines through %s", session.session_id, lost)
            if type(lost) is int:
                session.lost_through = max(session.lost_through, lost)
                self._settle(session)
        elif "exit" in message:
            session.exited = True
            exit_info = message["exit"]
            log.info("session %s: agent exited, status %s signal %s", session.session_id,
                     exit_info.get("status"), exit_info.get("signal"))
            # nothing can answer a request now: let the bridge drop every line
            session.open.clear()
            session.turn_from = None
            self._refuse_pending(session)
            self._exited(session)
            self._ack(session)

    def _hello(self, session: _Session, hello: object) -> None:
        if not isinstance(hello, dict):
            return
        session.greeted = True
        child, start = hello.get("child_pid"), hello.get("child_start")
        if type(child) is int:
            self._update_entry(session, agent_pid=child,
                               agent_start=float(start) if isinstance(start, int | float)
                               else None)
        next_seq = hello.get("next_seq")
        answered = hello.get("answered")
        if not session.settled and isinstance(answered, list):
            session.adapter.note_answered([a for a in answered if isinstance(a, str)])
        if not session.settled and session.replay_end is None:
            session.replay_end = next_seq - 1 if type(next_seq) is int else 0
            self._settle(session)
        self._ack(session)

    def _settle(self, session: _Session) -> None:
        """The replay ended: the adapter's held-back answers go out. With no answer to
        `initialize` in it, the session is not identified yet."""
        if session.settled or session.replay_end is None \
                or max(session.processed, session.lost_through) < session.replay_end:
            return
        session.settled = True
        session.fresh_from = None
        if not session.adapter.initialized:
            self._update_entry(session, identified=False)
        self._take(session, session.adapter.settle())

    def _line(self, session: _Session, seq: object, line: object) -> None:
        if type(seq) is not int or not isinstance(line, str):
            return
        if seq <= session.processed:
            self._ack(session)
            return
        adapter = session.adapter
        if not session.settled and not adapter.identified and session.processed == 0 \
                and seq > 1:
            # the last runtime acknowledged past Claude's answer to `initialize`, which it holds
            # back until then: that runtime identified the session. Its fresh `initialize` goes
            # out before what this line makes.
            again = adapter.adopt()
        else:
            again = Outgoing()
        replayed = not session.settled and (session.fresh_from is None
                                            or seq < session.fresh_from)
        out = adapter.on_line(line, replayed=replayed)
        out.lines[:0] = again.lines
        try:
            # a replayed line keeps the time it had, as the transcript does
            self._take(session, out, seq, stamp=not replayed)
        except OSError as error:
            log.error("session %s: spool append failed (%s)", session.session_id,
                      type(error).__name__)
            self._readopt(session, seq)
            return
        session.processed = seq
        session.known = _Known.of(adapter, session.known.prompted)
        if adapter.in_turn:
            session.turn_from = session.turn_from or seq
        else:
            session.turn_from = None
        if adapter.initialized:
            self._update_entry(session, identified=True)
        self._settle(session)
        if session.adapter is adapter:
            self._ack(session)

    def _ack(self, session: _Session) -> None:
        if session.exited:
            target = session.processed
        else:
            target = session.processed - 1
            if session.turn_from is not None:
                target = min(target, session.turn_from - 1)
            if session.open:
                target = min(target, min(session.open.values()) - 1)
            if not session.adapter.identified:
                target = 0  # a runtime that starts again must see Claude's answer itself
        if target > session.acked and session.client is not None \
                and self._send(session, lambda c: c.ack(target)):
            session.acked = target

    # ---- To the bridge, the spool and the front ----

    def _take(self, session: _Session, out: Outgoing, seq: int | None = None, *,
              done: Callable[[str], None] | None = None, stamp: bool = True) -> None:
        for n, event in enumerate(out.events, out.first_index):
            eid = event_id(session.session_id, session.generation, seq, n) \
                if seq is not None else str(uuid.uuid4())
            spool.append(self._record(session, event, eid), self._spool_dir)
        title = self._title_of(session, out)
        if title is not None and title != session.title_sent:
            session.title_sent = title
            spool.append(self._record(session, AgentEvent("agent.title", {"title": title}),
                                      str(uuid.uuid4())), self._spool_dir)
        if out.items or out.facts is not None:
            self._chat(session, out, stamp=stamp)
        acks = self._answered_reads(session, out) if session.history else out.acks
        held = session.adapter.held()
        session.open = {rid: session.open.get(rid, seq) for rid in held
                        if rid in session.open or seq is not None}
        if out.close:
            self._stop(session.session_id)
        if not out.lines:
            for ack in acks:
                self._channel.send_control(ack)
            return
        last = len(out.lines) - 1
        session.pending += [_Write(line, acks if n == last else [], done if n == last else None)
                            for n, line in enumerate(out.lines)]
        self._flush(session)

    def _title_of(self, session: _Session, out: Outgoing) -> str | None:
        """The conversation's name this output gives: the title fact an agent sends live
        (Codex's thread name, an ACP agent's `session_info_update`), else, for Claude at the
        end of a turn, the title its transcript holds (`history.claude_title`)."""
        title = (out.facts or {}).get("title")
        if isinstance(title, str) and title.strip():
            return " ".join(title.split())[:history.TITLE_MAX]
        if session.kind.name != "claude" \
                or not any(e.type == "agent.turn_ended" for e in out.events):
            return None
        entry = self._map.get(session.session_id)
        return history.claude_title(session.agent_session_id,
                                    entry.transcript_path if entry is not None else None)

    def _chat(self, session: _Session, out: Outgoing, *, stamp: bool = True) -> None:
        """The line's chat items to the chat service; with `stamp`, given the clock where the
        agent gives no time."""
        now = datetime.now(UTC).isoformat()
        for update in out.items if stamp else ():
            if update["op"] == "started" and "started_at" not in update:
                update["started_at"] = now
            elif update["op"] == "completed" and update.get("status") is not None \
                    and "ended_at" not in update:
                update["ended_at"] = now
        with self._chat_lock:
            requests = self._requests.setdefault(session.session_id, {})
            items = self._open_items.setdefault(session.session_id, {})
            for update in out.items:
                _keep_open(items, update)
                if "request_id" not in update:
                    continue
                if update["request_id"] is None:
                    requests.pop(update["id"], None)
                else:
                    requests[update["id"]] = update["request_id"]
            # an item that ended with no request open is no longer kept
            for item_id in [i for i, item in items.items()
                            if item.get("status") in ENDED and i not in requests]:
                del items[item_id]
            if out.facts:
                self._facts.setdefault(session.session_id, {}).update(out.facts)
        try:
            self._publish(session.session_id, out.items, out.facts)
        except Exception as error:  # noqa: BLE001 - the chat never stops a session's events;
            # no traceback, as its message might hold item text
            log.error("session %s: publishing chat items failed (%s)", session.session_id,
                      type(error).__name__)

    def _history(self, session_id: int, ack: str, after: int) -> None:
        session = self._sessions.get(session_id)
        out = None
        if session is not None and not session.exited and session.client is not None \
                and session.greeted and session.settled:
            out = session.adapter.history(ack, after)
        if out is None:
            self._replay(session_id, ack, None, None, None)
            return
        session.history.add(ack)
        try:
            self._take(session, out)
        except OSError as error:
            log.error("session %s: spool append failed (%s)", session_id, type(error).__name__)

    def _answered_reads(self, session: _Session, out: Outgoing) -> list[dict]:
        """The acks of `out` but those answering a history read `history_for` asked: each goes
        to `publish_replay` instead, with the read's items when it was answered, else as
        failed."""
        acks = []
        for ack in out.acks:
            if ack.get("ack") not in session.history:
                acks.append(ack)
                continue
            session.history.discard(ack["ack"])
            if ack.get("ok") and out.replay is not None:
                self._replay(session.session_id, ack["ack"], out.replay, out.replay_facts,
                             out.replay_turns, out.replay_stream)
            else:
                self._replay(session.session_id, ack["ack"], None, None, None)
        return acks

    def _replay(self, session_id: int, ack: str, items: list[dict] | None,
                facts: dict | None, turns: int | None, stream: str | None = None) -> None:
        """A history read's items to `publish_replay`, as the agent gave them: no clock, no
        open request kept for `snapshot`. Its facts only fill what the live facts leave unset,
        and are not kept either."""
        with self._chat_lock:
            live = self._facts.get(session_id, {})
            facts = {k: v for k, v in (facts or {}).items() if live.get(k) is None} or None
        try:
            self._publish_replay(session_id, ack, items, facts, turns, stream)
        except Exception as error:  # noqa: BLE001 - the chat never stops a session's events;
            # no traceback, as its message might hold item text
            log.error("session %s: publishing a history read failed (%s)", session_id,
                      type(error).__name__)

    def _record(self, session: _Session, event: AgentEvent, eid: str) -> dict:
        return {"v": 1, "event_id": eid, "at": datetime.now(UTC).isoformat(), "type": event.type,
                "session_id": session.session_id, "generation": session.generation,
                "agent_session_id": event.agent_session_id or session.agent_session_id,
                "fields": event.fields}

    def _flush(self, session: _Session) -> None:
        while session.pending and session.client is not None and session.greeted:
            write = session.pending[0]
            if not self._send(session, lambda c, line=write.line: c.write(line)):
                return
            session.pending.pop(0)
            for ack in write.acks:
                self._channel.send_control(ack)
            if write.done is not None:
                write.done("written")
        # a stopped session's input closes once the lines before it (an ACP agent's
        # `session/cancel`) are written, so they never meet a closed input
        if session.closing and not session.pending and session.client is not None \
                and session.greeted and not session.close_sent:
            session.close_sent = self._send(session, lambda c: c.close_child())

    def _send(self, session: _Session, call: Callable[[BridgeClient], None]) -> bool:
        try:
            call(session.client)
        except OSError:
            self._lost(session)
            return False
        return True

    # ---- From the fronts ----

    def _frame(self, frame: dict) -> None:
        ack = frame.get("ack")
        if not isinstance(ack, str):
            log.warning("a %s frame without an ack was dropped", frame.get("t"))
            return
        if frame.get("t") not in FRAMES:
            return
        session = self._sessions.get(_session_id(frame.get("session")))
        if session is None or session.exited:
            self._channel.send_control(_refused(ack, "not_mapped"))
            return
        if session.client is None or not session.greeted or not session.settled:
            # nothing would reach Claude now, or the adapter has not seen the whole replay yet
            self._channel.send_control(_refused(ack, "busy"))
            return
        out = self._command(session, frame, ack)
        try:
            self._take(session, out)
        except OSError as error:
            log.error("session %s: spool append failed (%s)", session.session_id,
                      type(error).__name__)
            self._channel.send_control(_refused(ack, "busy"))
            self._readopt(session, session.processed + 1)
            return
        self._ack(session)

    def _command(self, session: _Session, frame: dict, ack: str) -> Outgoing:
        kind = frame.get("t")
        adapter = session.adapter
        if kind == "prompt":
            text = frame.get("text")
            if not isinstance(text, str):
                return Outgoing(acks=[_refused(ack, "bad_frame")])
            if not adapter.initialized:
                return Outgoing(acks=[_refused(ack, "busy")])
            return adapter.prompt(text, ack)
        if kind == "mode":
            mode = frame.get("mode")
            if not isinstance(mode, str) or mode not in session.kind.modes:
                return Outgoing(acks=[_refused(ack, "bad_mode")])
            if mode in self._forbidden:
                return Outgoing(acks=[_refused(ack, "forbidden")])
            return adapter.set_mode(mode, ack)
        if kind == "model":
            model, effort = frame.get("model"), frame.get("effort")
            if not isinstance(model, str) or model not in self._catalog.models(session.kind.name):
                return Outgoing(acks=[_refused(ack, "unknown_model")])
            if effort is not None and (not isinstance(effort, str) or effort not in
                                       self._catalog.efforts(session.kind.name, model)):
                return Outgoing(acks=[_refused(ack, "bad_effort")])
            return adapter.set_model(model, ack, effort)
        if kind == "decide":
            request_id, decision = frame.get("request_id"), frame.get("decision")
            answers = frame.get("answers")
            if not isinstance(request_id, str) or (decision is None) == (answers is None) \
                    or not isinstance(decision, str | None) \
                    or not isinstance(answers, dict | None):
                return Outgoing(acks=[_refused(ack, "bad_decision")])
            return adapter.decide(request_id, decision, answers, ack)
        return adapter.interrupt(ack)

    def _stop(self, session_id: int) -> None:
        session = self._sessions.get(session_id)
        if session is None:
            return
        self._take(session, session.adapter.shutdown())
        session.closing = True
        self._flush(session)
