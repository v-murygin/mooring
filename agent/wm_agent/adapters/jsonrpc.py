"""JSON-RPC, one message per line: Codex's `app-server` leaves out the `jsonrpc` field, ACP agents
send `"jsonrpc": "2.0"`. A line becomes a message and back; anything else is `None`."""
import json
from dataclasses import dataclass
from typing import Any

VERSION = "2.0"


@dataclass(frozen=True)
class Request:
    id: int | str
    method: str
    params: dict | list | None


@dataclass(frozen=True)
class Notification:
    method: str
    params: dict | list | None


@dataclass(frozen=True)
class Result:
    id: int | str
    value: Any


@dataclass(frozen=True)
class JsonRpcError:
    id: int | str | None
    code: int
    message: str
    data: Any = None


Message = Request | Notification | Result | JsonRpcError


def _is_id(value: object) -> bool:
    return isinstance(value, str) or (isinstance(value, int) and not isinstance(value, bool))


def _is_params(value: object) -> bool:
    return value is None or isinstance(value, (dict, list))


class Codec:
    """`with_version` writes and requires `"jsonrpc": "2.0"`; without it a line's version field is
    neither written nor read. Request ids are this side's own integers from 1, never reused."""

    def __init__(self, with_version: bool):
        self.with_version = with_version
        self._last_id = 0

    def _line(self, body: dict) -> str:
        if self.with_version:
            body = {"jsonrpc": VERSION, **body}
        return json.dumps(body, separators=(",", ":"), ensure_ascii=False)

    def request(self, method: str, params: dict | list | None) -> tuple[int, str]:
        self._last_id += 1
        body: dict = {"id": self._last_id, "method": method}
        if params is not None:
            body["params"] = params
        return self._last_id, self._line(body)

    def notify(self, method: str, params: dict | list | None) -> str:
        body: dict = {"method": method}
        if params is not None:
            body["params"] = params
        return self._line(body)

    def result(self, id: int | str, value: Any) -> str:
        return self._line({"id": id, "result": value})

    def error(self, id: int | str | None, code: int, message: str) -> str:
        return self._line({"id": id, "error": {"code": code, "message": message}})

    def parse(self, line: str) -> Message | None:
        try:
            body = json.loads(line)
        except (ValueError, RecursionError):
            return None
        if not isinstance(body, dict):
            return None
        if self.with_version and body.get("jsonrpc") != VERSION:
            return None
        if "method" in body:
            return self._call(body)
        if "id" not in body or ("result" in body) == ("error" in body):
            return None
        if "result" in body:
            return Result(body["id"], body["result"]) if _is_id(body["id"]) else None
        return self._error(body)

    @staticmethod
    def _call(body: dict) -> Request | Notification | None:
        method, params = body["method"], body.get("params")
        if not isinstance(method, str) or not method or not _is_params(params):
            return None
        if "result" in body or "error" in body:
            return None
        if "id" not in body:
            return Notification(method, params)
        return Request(body["id"], method, params) if _is_id(body["id"]) else None

    @staticmethod
    def _error(body: dict) -> JsonRpcError | None:
        id, error = body["id"], body["error"]
        if not (id is None or _is_id(id)) or not isinstance(error, dict):
            return None
        code, message = error.get("code"), error.get("message")
        if not isinstance(code, int) or isinstance(code, bool) or not isinstance(message, str):
            return None
        return JsonRpcError(id, code, message, error.get("data"))
