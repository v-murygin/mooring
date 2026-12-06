import json

import pytest

from wm_agent.adapters import jsonrpc
from wm_agent.adapters.jsonrpc import Codec, JsonRpcError, Notification, Request, Result


def _messages(codec: Codec) -> list[str]:
    _, request = codec.request("thread/start", {"cwd": "/work/proj"})
    return [request, codec.notify("initialized", None), codec.notify("x/y", {"a": 1}),
            codec.result(7, {"decision": "accept"}), codec.result("srv-1", None),
            codec.error(3, -32601, "not supported")]


def test_round_trip_without_version():
    codec = Codec(with_version=False)
    lines = _messages(codec)
    assert all("jsonrpc" not in json.loads(line) for line in lines)
    assert all("\n" not in line for line in lines)
    assert [codec.parse(line) for line in lines] == [
        Request(1, "thread/start", {"cwd": "/work/proj"}),
        Notification("initialized", None),
        Notification("x/y", {"a": 1}),
        Result(7, {"decision": "accept"}),
        Result("srv-1", None),
        JsonRpcError(3, -32601, "not supported"),
    ]
    assert json.loads(lines[1]) == {"method": "initialized"}


def test_round_trip_with_version():
    codec = Codec(with_version=True)
    lines = _messages(codec)
    assert all(json.loads(line)["jsonrpc"] == "2.0" for line in lines)
    assert codec.parse(lines[0]) == Request(1, "thread/start", {"cwd": "/work/proj"})
    assert codec.parse(lines[5]) == JsonRpcError(3, -32601, "not supported")
    # A line without the version is not JSON-RPC 2.0.
    assert codec.parse('{"id":1,"result":{}}') is None
    # Codex's lines carry no version; a codec without it reads both.
    assert Codec(with_version=False).parse(lines[3]) == Result(7, {"decision": "accept"})


def test_error_keeps_its_data():
    codec = Codec(with_version=False)
    line = '{"id":2,"error":{"code":-32000,"message":"no","data":{"k":1}}}'
    assert codec.parse(line) == JsonRpcError(2, -32000, "no", {"k": 1})
    assert codec.parse('{"id":null,"error":{"code":-32700,"message":"parse"}}') == \
        JsonRpcError(None, -32700, "parse")


@pytest.mark.parametrize("line", [
    "", "   ", "not json", "[1,2]", '"text"', "42", "null", "{}",
    '{"id":1}',
    '{"id":true,"result":{}}',
    '{"id":1.5,"result":{}}',
    '{"id":{"a":1},"method":"x"}',
    '{"method":5}',
    '{"method":""}',
    '{"method":"x","params":"text"}',
    '{"id":1,"result":{},"error":{"code":1,"message":"m"}}',
    '{"id":1,"error":"boom"}',
    '{"id":1,"error":{"code":"1","message":"m"}}',
    '{"id":1,"error":{"code":1}}',
    '{"id":1,"error":{"code":true,"message":"m"}}',
    '{"id":1,"method":"x","result":{}}',
    "{\"id\":1,\"result\":" + "[" * 200000 + "]" * 200000 + "}",
])
def test_garbage_lines_are_none(line):
    assert Codec(with_version=False).parse(line) is None


def test_ids_are_never_reused():
    codec = Codec(with_version=False)
    ids = [codec.request("m", {})[0] for _ in range(50)]
    assert ids == list(range(1, 51))
    other = Codec(with_version=False)
    assert other.request("m", {})[0] == 1
    assert codec.request("m", {})[0] == 51


def test_message_is_one_of_four_kinds():
    assert jsonrpc.Message == Request | Notification | Result | JsonRpcError
