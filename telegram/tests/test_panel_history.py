"""The panel history client: `PanelInput.history` against the panel's internal route."""

import logging

import pytest
from fake_panel import FakePanel

from wm_telegram.panel_input import PanelInput

TOKEN = "telegram-bearer-secret"
ITEM = {"claude_session_id": "0b5f0a52-6a43-4c8e-9a1d-1f0e8a7c2d11", "cwd": "/Users/me/dev/foo",
        "title": "fix flaky tests", "last_at": "2026-11-21T10:00:00+00:00"}


@pytest.fixture
def panel():
    fake = FakePanel().start()
    try:
        yield fake
    finally:
        fake.stop()


@pytest.fixture
def client(panel):
    return PanelInput(panel.url + "/", TOKEN, timeout=0.5)


@pytest.mark.parametrize("status, body, result", [
    (200, {"items": [ITEM]}, ("ok", [ITEM])),
    (200, {"items": []}, ("ok", [])),
    # Items the screens cannot name are dropped; a field that is not a string is None.
    (200, {"items": [ITEM, "junk", {"cwd": "/x"}, {"claude_session_id": 7},
                     {"claude_session_id": "abc", "cwd": 3, "title": "", "last_at": None}]},
     ("ok", [ITEM, {"claude_session_id": "abc", "cwd": None, "title": None, "last_at": None}])),
    (503, {"reason": "offline"}, ("offline", None)),
    (504, {"reason": "timeout"}, ("timeout", None)),
    (401, {"reason": "unauthorized"}, ("unreachable", None)),
    (404, {"reason": "not_found"}, ("unreachable", None)),
    (500, "<html>boom</html>", ("unreachable", None)),
    (200, "not json", ("unreachable", None)),
    (200, {"items": "nope"}, ("unreachable", None)),
    (200, ["a", "list"], ("unreachable", None)),
    ("hung", None, ("unreachable", None)),
    ("absent", None, ("unreachable", None)),
    ("unset", None, ("unreachable", None)),
])
def test_history_maps_every_answer(client, panel, status, body, result):
    if status == "hung":
        panel.hang_seconds = 2
        client = PanelInput(panel.url, TOKEN, timeout=0.2)
    elif status == "absent":
        client = PanelInput("http://127.0.0.1:1", TOKEN, timeout=0.5)
    elif status == "unset":
        client = PanelInput("", TOKEN)
    else:
        panel.script = [(status, body)]
    assert client.history(1) == result


def test_history_sends_the_telegram_bearer_and_never_leaks_it(client, panel, capsys, caplog):
    caplog.set_level(logging.DEBUG)
    panel.script = [(200, {"items": [ITEM]}), (401, {"reason": "unauthorized"}),
                    (503, {"reason": "offline"})]
    for _ in range(3):
        client.history(7)
    assert [(method, path, body) for method, path, body in panel.calls] == [
        ("GET", "/internal/machines/7/history", None)] * 3
    assert all(h["Authorization"] == f"Bearer {TOKEN}" for h in panel.headers)
    assert PanelInput("http://127.0.0.1:1", TOKEN, timeout=0.5).history(7)[0] == "unreachable"
    out = capsys.readouterr()
    assert TOKEN not in out.out + out.err + caplog.text
