"""A Codex adapter driven by a fixture of `tests/fakes_codex.py`'s folder.

`Script` plays a fixture's records in order: an `out` line goes to the adapter, with the id of a
recorded answer changed to the id the adapter gave that request; an `in` request the adapter
should write is matched with what it wrote (the recorded params a subset of its own), after the
command that writes it (`prompt` for `turn/start` and `turn/steer`, `interrupt`, `history`) when
the adapter has not written one yet; an `in` answer to a server request is the owner's decision,
made with `decide` and compared with what the adapter wrote. Every line the adapter writes is
checked against the pinned schema.
"""
import json
from functools import cache

from tests.fakes_codex import FIXTURES
from tests.jsonschema_lite import Schema
from wm_agent import devrecord
from wm_agent.adapters import Outgoing
from wm_agent.adapters.codex import CODEX_MODE, DECISIONS, CodexAdapter

SCHEMA_FILE = FIXTURES / "schema" / "codex_app_server_protocol.schemas.json"
STARTS = {"thread/start": "new", "thread/resume": "resume", "thread/fork": "fork"}
ANSWERS = {
    "item/commandExecution/requestApproval": "CommandExecutionRequestApprovalResponse",
    "item/fileChange/requestApproval": "FileChangeRequestApprovalResponse",
    "item/tool/requestUserInput": "ToolRequestUserInputResponse",
    "item/permissions/requestApproval": "PermissionsRequestApprovalResponse",
    "mcpServer/elicitation/request": "McpServerElicitationRequestResponse",
}
REVERSE = {v: k for k, v in DECISIONS.items()}


@cache
def schema() -> Schema:
    return Schema(SCHEMA_FILE)


def records(name: str) -> list[tuple[str, dict]]:
    _, found = devrecord.load(FIXTURES / f"{name}.jsonl")
    return [(r["dir"], json.loads(r["line"])) for r in found if "line" in r]


def contains(big: object, small: object) -> bool:
    if isinstance(small, dict):
        return isinstance(big, dict) and all(k in big and contains(big[k], v)
                                             for k, v in small.items())
    return big == small


def start_of(name: str) -> dict:
    """The adapter's arguments for the session the fixture's thread request starts."""
    for direction, body in records(name):
        if direction == "in" and body.get("method") in STARTS:
            params = body["params"]
            mode = next(m for m, pair in CODEX_MODE.items()
                        if pair == (params["approvalPolicy"], params["sandbox"]))
            return {"mode": mode, "model": params.get("model"), "cwd": params.get("cwd"),
                    "start": STARTS[body["method"]], "source": params.get("threadId")}
    raise AssertionError(f"{name} starts no thread")


class Peer:
    def __init__(self, adapter: CodexAdapter) -> None:
        self.adapter = adapter
        self.written: list[dict] = []
        self.events = []
        self.acks: list[dict] = []
        self.items: list[dict] = []
        self.facts: list[dict] = []
        # The server requests sent to the adapter, by id, for the schema of their answers.
        self.server_methods: dict[str, str] = {}
        self._acks = 0

    def take(self, out: Outgoing | None) -> Outgoing | None:
        if out is None:
            return None
        for line in out.lines:
            body = json.loads(line)
            assert "jsonrpc" not in body
            errors = self._errors(body)
            assert errors == [], (body, errors)
            self.written.append(body)
        self.events += out.events
        self.acks += out.acks
        self.items += out.items
        if out.facts is not None:
            self.facts.append(out.facts)
        return out

    def _errors(self, body: dict) -> list[str]:
        if "method" in body:
            kind = "ClientRequest" if "id" in body else "ClientNotification"
            return schema().errors(body, kind)
        if "error" in body:
            return schema().errors(body, "JSONRPCError")
        method = self.server_methods.get(json.dumps(body.get("id")))
        return schema().errors(body["result"], ANSWERS[method]) if method in ANSWERS \
            else [f"an answer to an unknown request {body.get('id')}"]

    def send(self, body: dict, *, replayed: bool = False) -> Outgoing:
        if "method" in body and "id" in body:
            self.server_methods[json.dumps(body["id"])] = body["method"]
        return self.take(self.adapter.on_line(json.dumps(body), replayed=replayed))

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


class Script:
    """One fixture played against a peer."""

    def __init__(self, peer: Peer, name: str) -> None:
        self.peer = peer
        self.records = records(name)
        self.position = 0
        self.ids: dict[str, object] = {}
        self._matched: set[int] = set()

    @classmethod
    def begin(cls, name: str, session_id: int = 7, **overrides) -> "Script":
        args = {**start_of(name), **overrides}
        peer = Peer(CodexAdapter(session_id, args.pop("mode"), **args))
        peer.take(peer.adapter.begin())
        return cls(peer, name)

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

    def run_to(self, method: str) -> None:
        """Plays records up to the first `out` notification or request of `method`."""
        self.run(until=lambda d, b: d == "out" and b.get("method") == method)

    def _out(self, body: dict) -> None:
        if "method" not in body and json.dumps(body.get("id")) in self.ids:
            body = {**body, "id": self.ids[json.dumps(body["id"])]}
        self.peer.send(body)

    def _unmatched(self, method: str) -> int | None:
        """The first written line of `method` not matched yet; a thread request matches a
        recorded one of another start (a test that resumes a fixture's thread)."""
        methods = STARTS if method in STARTS else (method,)
        return next((i for i, w in enumerate(self.peer.written)
                     if i not in self._matched and w.get("method") in methods), None)

    def _in(self, body: dict) -> None:
        method = body.get("method")
        if method is None:
            self._answer(body)
            return
        if self._unmatched(method) is None:
            self._act(method, body.get("params") or {})
        index = self._unmatched(method)
        assert index is not None, f"the adapter wrote no {method}: {self.peer.methods()}"
        self._matched.add(index)
        written = self.peer.written[index]
        recorded = {k: v for k, v in (body.get("params") or {}).items() if k != "clientInfo"}
        if written["method"] != method:
            recorded = {}
        assert contains(written.get("params") or {}, recorded), (written, body)
        if "id" in body:
            self.ids[json.dumps(body["id"])] = written["id"]

    def _act(self, method: str, params: dict) -> None:
        peer = self.peer
        if method in ("turn/start", "turn/steer"):
            peer.prompt(params["input"][0]["text"])
        elif method == "turn/interrupt":
            peer.take(peer.adapter.interrupt(peer.ack_id()))
        elif method == "thread/read":
            peer.take(peer.adapter.history(peer.ack_id()))

    def request_id(self, rpc_id: object) -> str:
        """The request id core sees for the server request with this JSON-RPC id."""
        return next(request_id for request_id, request in self.peer.adapter._requests.items()
                    if request.rpc_id == rpc_id)

    def _answer(self, body: dict) -> None:
        peer = self.peer
        request_id = self.request_id(body["id"])
        result = body["result"]
        if "decision" in result:
            out = peer.take(peer.adapter.decide(request_id, REVERSE[result["decision"]], None,
                                                peer.ack_id()))
        else:
            request = peer.adapter._requests[request_id]
            texts = request.questions
            answers = {texts[qid]: a["answers"][0] for qid, a in result["answers"].items()}
            out = peer.take(peer.adapter.decide(request_id, None, answers, peer.ack_id()))
        assert [json.loads(line) for line in out.lines] == [body]
