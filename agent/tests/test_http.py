import io
import json
import logging
import random
import socket
import urllib.error

import pytest

from wm_agent import http as wm_http
from wm_agent.http import RETRY_ATTEMPTS, CoreClient, CoreUnreachable


class _Response:
    def __init__(self, status, body):
        self.status = status
        self._body = body

    def read(self):
        return self._body

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False


@pytest.fixture
def sleeps(monkeypatch):
    recorded = []
    monkeypatch.setattr(wm_http.time, "sleep", recorded.append)
    monkeypatch.setattr(random, "uniform", lambda a, b: b)
    return recorded


def _urlopen(monkeypatch, *outcomes):
    """Each outcome is an exception to raise or a (status, body) to return."""
    calls = []
    queue = list(outcomes)

    def fake(request, timeout=None):
        calls.append((request, timeout))
        outcome = queue.pop(0) if len(queue) > 1 else queue[0]
        if isinstance(outcome, BaseException):
            raise outcome
        return _Response(*outcome)

    monkeypatch.setattr(wm_http.urllib.request, "urlopen", fake)
    return calls


def _http_error(code, body=b"{}"):
    return urllib.error.HTTPError("http://core/x", code, "err", {}, io.BytesIO(body))


def test_retry_ladder_doubles_to_30s_with_jitter(monkeypatch, sleeps):
    calls = _urlopen(monkeypatch, urllib.error.URLError("down"))
    with pytest.raises(CoreUnreachable):
        CoreClient("http://core", "t").request("GET", "/x")
    assert len(calls) == RETRY_ATTEMPTS == 6
    assert sleeps == [1, 2, 4, 8, 16]


def test_the_jitter_never_goes_below_three_quarters_of_the_step(monkeypatch, sleeps):
    monkeypatch.setattr(random, "uniform", lambda a, b: a)
    _urlopen(monkeypatch, urllib.error.URLError("down"))
    with pytest.raises(CoreUnreachable):
        CoreClient("http://core", "t").request("GET", "/x")
    assert all(got >= 0.75 * step for got, step in zip(sleeps, [1, 2, 4, 8, 16]))
    assert len(sleeps) == 5


def test_unreachable_names_the_error_type_only(monkeypatch, sleeps):
    _urlopen(monkeypatch, TimeoutError("http://core/secret?token=abc"))
    with pytest.raises(CoreUnreachable) as raised:
        CoreClient("http://core", "tok").request("GET", "/x")
    assert str(raised.value) == "TimeoutError"


def test_a_4xx_is_not_retried(monkeypatch, sleeps):
    calls = _urlopen(monkeypatch, _http_error(409, b'{"detail": "taken"}'))
    assert CoreClient("http://core", "t").request("POST", "/x", {"a": 1}) == (
        409, {"detail": "taken"})
    assert len(calls) == 1
    assert sleeps == []


def test_a_5xx_is_retried_and_retry_false_makes_one_attempt(monkeypatch, sleeps):
    calls = _urlopen(monkeypatch, _http_error(503), (200, b'{"ok": true}'))
    assert CoreClient("http://core", "t").request("GET", "/x") == (200, {"ok": True})
    assert len(calls) == 2
    assert sleeps == [1]

    sleeps.clear()
    calls = _urlopen(monkeypatch, _http_error(503))
    assert CoreClient("http://core", "t").request("GET", "/x", retry=False)[0] == 503
    assert len(calls) == 1
    assert sleeps == []


def test_retry_false_raises_on_a_transport_error_after_one_attempt(monkeypatch, sleeps):
    calls = _urlopen(monkeypatch, ConnectionResetError())
    with pytest.raises(CoreUnreachable):
        CoreClient("http://core", "t").request("GET", "/x", retry=False)
    assert len(calls) == 1


def test_a_non_json_body_reads_as_empty(monkeypatch, sleeps):
    _urlopen(monkeypatch, (200, b"<html>"))
    assert CoreClient("http://core", None).request("GET", "/x") == (200, {})


def test_the_request_shape_and_timeout(monkeypatch, sleeps):
    calls = _urlopen(monkeypatch, (200, b"{}"))
    CoreClient("http://core/", "t", timeout=7).request("POST", "/p", {"a": 1})
    CoreClient("http://core/", "t", timeout=7).request("POST", "/p", timeout=2)
    request, timeout = calls[0]
    assert request.full_url == "http://core/p"
    assert request.get_method() == "POST"
    assert json.loads(request.data) == {"a": 1}
    assert request.get_header("Content-type") == "application/json"
    assert request.get_header("User-agent") == "workflow-murygin-agent"
    assert timeout == 7
    assert calls[1][1] == 2


def test_no_token_means_no_authorization_header(monkeypatch, sleeps):
    calls = _urlopen(monkeypatch, (200, b"{}"))
    CoreClient("http://core", None).request("GET", "/x")
    assert calls[0][0].get_header("Authorization") is None


def test_the_bearer_is_sent_and_never_logged(monkeypatch, sleeps, caplog):
    caplog.set_level(logging.DEBUG)
    calls = _urlopen(monkeypatch, urllib.error.URLError("down"))
    with pytest.raises(CoreUnreachable) as raised:
        CoreClient("http://core", "s3cret-token").request("GET", "/x")
    assert calls[0][0].get_header("Authorization") == "Bearer s3cret-token"
    assert "s3cret-token" not in caplog.text
    assert "s3cret-token" not in str(raised.value)


def test_a_sent_request_without_an_answer_may_have_reached_core():
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
        client = CoreClient(f"http://127.0.0.1:{port}", None)
        with pytest.raises(CoreUnreachable) as caught:
            client.request("POST", "/x", {}, retry=False, timeout=0.2)
    assert caught.value.maybe_sent is True


def test_a_refused_connection_never_reached_core():
    with socket.create_server(("127.0.0.1", 0)) as listener:
        port = listener.getsockname()[1]
    client = CoreClient(f"http://127.0.0.1:{port}", None)
    with pytest.raises(CoreUnreachable) as caught:
        client.request("POST", "/x", {}, retry=False, timeout=2)
    assert caught.value.maybe_sent is False
