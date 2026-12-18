"""An ACP adapter driven by a fixture of `tests/fakes_acp.py`'s folders.

`Script` plays a fixture's records in order from where it is put: an `out` line goes to the
adapter, with the id of a recorded answer changed to the id the adapter gave that request; an `in`
request the adapter should write is matched with what it wrote (the recorded params a subset of
its own), after the command that writes it (`prompt` for `session/prompt`, `interrupt` for
`session/cancel`, `set_mode` or `set_model` for a setting) when the adapter has not written one
yet; a recorded setting the adapter has no reason to write (the value the agent runs already, or
a model it refuses before writing) is passed over with its answer; an `in` answer to a permission request is the owner's decision, made with `decide` (or the
cancel's own answer) and compared with what the adapter wrote. Every line the adapter writes is
JSON-RPC 2.0.
"""
import json

from tests.fakes_acp import FIXTURES, substitute_cwd
from wm_agent import devrecord
from wm_agent.adapters import Outgoing
from wm_agent.adapters.acp import AcpAdapter
from wm_agent.adapters.acp_profiles import PROFILES, Profile

VERSIONS = {"hermes": "0.23.4", "agy": "1.5.25", "opencode": "2.4.5"}
CWD = "/home/user/proj"
STARTS = ("session/new", "session/load", "session/resume", "session/fork")


def profile(agent: str) -> Profile:
    return PROFILES[agent]


# What a session starts with to write what a turn fixture's script sets first: agy's turns are
# recorded at effort low.
START = {"agy": {"effort": "low"}}


def path(agent: str, name: str):
    return FIXTURES / agent / VERSIONS[agent] / f"{name}.jsonl"


def hand_written(agent: str, name: str) -> bool:
    return path(agent, name).read_text(encoding="utf-8").startswith("# Hand-written")


def needs_recording(agent: str, *names: str):
    """A skip, by name and with its reason, for a test whose point is a fact of the agent's
    wire that only a recording of these fixtures shows; it runs once they are recorded."""
    import pytest
    written = [f"{agent}/{n}" for n in names if hand_written(agent, n)]
    return pytest.mark.skipif(bool(written), reason=(
        f"{', '.join(written)} hand-written until the owner records it on a Mac with "
        "`mooring dev record` (docs/development.md); the test checks the wire, not the schema"))


def records(agent: str, name: str) -> list[tuple[str, dict]]:
    """The fixture's lines, with the recorded `cwd` replaced by `CWD` in what the client sends."""
    _, found = devrecord.load(path(agent, name))
    found = substitute_cwd(found, CWD)
    return [(r["dir"], json.loads(r["line"])) for r in found if "line" in r]


def answer_to(agent: str, name: str, method: str, nth: int = 0) -> dict:
    """The agent's answer to the fixture's `nth` request of `method`."""
    found = records(agent, name)
    ids = [b["id"] for d, b in found if d == "in" and b.get("method") == method]
    return next(b for d, b in found if d == "out" and "method" not in b and b["id"] == ids[nth])


def contains(big: object, small: object) -> bool:
    if isinstance(small, dict):
        return isinstance(big, dict) and all(k in big and contains(big[k], v)
                                             for k, v in small.items())
    return big == small


class Peer:
    def __init__(self, adapter: AcpAdapter) -> None:
        self.adapter = adapter
        self.written: list[dict] = []
        self.events = []
        self.acks: list[dict] = []
        self.items: list[dict] = []
        self.facts: list[dict] = []
        self.closed = False
        self._acks = 0

    def take(self, out: Outgoing | None) -> Outgoing | None:
        if out is None:
            return None
        for line in out.lines:
            body = json.loads(line)
            assert body["jsonrpc"] == "2.0", body
            self.written.append(body)
        self.events += out.events
        self.acks += out.acks
        self.items += out.items
        if out.facts is not None:
            self.facts.append(out.facts)
        self.closed = self.closed or out.close
        return out

    def send(self, body: dict, *, replayed: bool = False) -> Outgoing:
        return self.take(self.adapter.on_line(json.dumps(body), replayed=replayed))

    def reply(self, method: str, answer: dict) -> Outgoing:
        """`answer` (a fixture's result or error line) to the adapter's last request of
        `method`."""
        request = [w for w in self.written if w.get("method") == method][-1]
        return self.send({**answer, "id": request["id"]})

    def ack_id(self) -> str:
        self._acks += 1
        return f"a{self._acks}"

    def prompt(self, text: str) -> Outgoing:
        return self.take(self.adapter.prompt(text, self.ack_id()))

    def of(self, event_type: str) -> list:
        return [e for e in self.events if e.type == event_type]

    def types(self) -> list[str]:
        return [e.type for e in self.events]

    def methods(self) -> list[str]:
        return [w.get("method") for w in self.written]


def started(agent: str = "hermes", name: str = "turn-edit-approved", mode: str = "ask",
            **kwargs) -> "Script":
    """The fixture's session opened: `initialize` and its session request answered as
    recorded; the script stands after the session request's answer."""
    peer = Peer(AcpAdapter(7, mode, profile=profile(agent), cwd=CWD,
                           **{**(START.get(agent, {}) if name.startswith("turn-") else {}),
                              **kwargs}))
    peer.take(peer.adapter.begin())
    script = Script(peer, agent, name)
    # past `initialize`'s answer, up to the session request's
    script.run(until=lambda d, b: d == "in" and b.get("method") in STARTS)
    script.run(until=lambda d, b: d == "out" and "method" not in b)
    script.step()
    script.run(until=lambda d, b: not (d == "out" and "method" in b))
    return script


class Script:
    """One fixture played against a peer."""

    def __init__(self, peer: Peer, agent: str, name: str) -> None:
        self.peer = peer
        self.agent = agent
        self.records = records(agent, name)
        self.position = 0
        self.ids: dict[str, object] = {}
        self._matched: set[int] = set()
        # recorded requests the adapter writes no counterpart of, whose answers are passed over
        self._passed: set[str] = set()

    def next_record(self) -> tuple[str, dict] | None:
        return self.records[self.position] if self.position < len(self.records) else None

    def run(self, until=None) -> None:
        """Plays records until one for which `until(direction, body)` holds, or the end."""
        while (record := self.next_record()) is not None:
            if until is not None and until(*record):
                return
            self.position += 1
            direction, body = record
            if direction == "out":
                self._out(body)
            else:
                self._in(body)

    def step(self) -> None:
        """Plays the next record."""
        direction, body = self.records[self.position]
        self.position += 1
        self._out(body) if direction == "out" else self._in(body)

    def run_to(self, method: str) -> None:
        self.run(until=lambda d, b: d == "out" and b.get("method") == method)

    def _out(self, body: dict) -> None:
        if "method" not in body and json.dumps(body.get("id")) in self._passed:
            return
        if "method" not in body and json.dumps(body.get("id")) in self.ids:
            body = {**body, "id": self.ids[json.dumps(body["id"])]}
        self.peer.send(body)

    def _unmatched(self, method: str, params: dict) -> int | None:
        methods = STARTS if method in STARTS else (method,)
        return next((i for i, w in enumerate(self.peer.written)
                     if i not in self._matched and w.get("method") in methods
                     and (method != "session/set_config_option"
                          or w["params"].get("configId") == params.get("configId"))), None)

    def _in(self, body: dict) -> None:
        method = body.get("method")
        if method is None:
            self._answer(body)
            return
        params = body.get("params") or {}
        if self._unmatched(method, params) is None:
            self._act(method, params)
        index = self._unmatched(method, params)
        if index is None and method == "session/set_config_option":
            self._passed.add(json.dumps(body["id"]))
            return
        assert index is not None, f"the adapter wrote no {method}: {self.peer.methods()}"
        self._matched.add(index)
        written = self.peer.written[index]
        recorded = {k: v for k, v in (body.get("params") or {}).items() if k != "clientInfo"}
        if written["method"] == method:
            assert contains(written.get("params") or {}, recorded), (written, body)
        if "id" in body:
            self.ids[json.dumps(body["id"])] = written["id"]

    def _act(self, method: str, params: dict) -> None:
        peer = self.peer
        adapter = peer.adapter
        if method == "session/prompt":
            peer.prompt(params["prompt"][0]["text"])
        elif method == "session/cancel":
            peer.take(adapter.interrupt(peer.ack_id()))
        elif method == "session/set_config_option":
            modes = {pair: mode for mode, pair in adapter.profile.modes.items()}
            pair = (params["configId"], params["value"])
            if pair in modes:
                peer.take(adapter.set_mode(modes[pair], peer.ack_id()))
            else:
                peer.take(adapter.set_model(params["value"], peer.ack_id()))
        elif method == "session/set_mode":
            modes = {value: mode for mode, (_, value) in adapter.profile.modes.items()}
            peer.take(adapter.set_mode(modes[params["modeId"]], peer.ack_id()))

    def request_id(self, rpc_id: object) -> str:
        return next(request_id for request_id, request in self.peer.adapter._requests.items()
                    if request.rpc_id == rpc_id)

    def _answer(self, body: dict) -> None:
        """The owner's decision on a permission request, or the cancel's answer to one."""
        peer = self.peer
        outcome = body["result"]["outcome"]
        key = json.dumps(body["id"])
        written = [w for w in peer.written if "method" not in w and json.dumps(w["id"]) == key]
        if outcome["outcome"] == "cancelled":
            assert written and written[-1] == body, (written, body)
            return
        request_id = self.request_id(body["id"])
        options = peer.adapter._requests[request_id].options
        decision = next(d for d, option_id in options.items()
                        if option_id == outcome["optionId"])
        out = peer.take(peer.adapter.decide(request_id, decision, None, peer.ack_id()))
        assert [json.loads(line) for line in out.lines] == [body]
