"""The push sender against an in-process core and push service."""
import asyncio
import json
import logging

from test_webpush import AS_PRIVATE, AS_PUBLIC, AUTH, UA_PRIVATE, UA_PUBLIC, _decrypt

from wm_panel import config, push, upstream

KEYS = push.VapidKeys(AS_PUBLIC, AS_PRIVATE, "https://agents.example")
SECRET_TITLE = "cs-7 needs input"
SECRET_TEXT = "Allow Bash: rm -rf build/secret-dir?"


def _sub(sub_id, endpoint):
    return {"id": sub_id, "endpoint": endpoint, "p256dh": UA_PUBLIC, "auth": AUTH}


class FakeCore:
    """`upstream.call` in shape: records calls, answers one claim, then nothing."""

    def __init__(self, notification=None, subscriptions=(), down=False):
        self.calls = []
        self.claims = [{"notification": notification, "subscriptions": list(subscriptions)}]
        self.down = down

    def __call__(self, method, path, body=None):
        self.calls.append((method, path, body))
        if self.down:
            raise upstream.UpstreamDown("ConnectError")
        if path == "/api/outbox/push/claim":
            return 200, (self.claims.pop(0) if self.claims else {"notification": None})
        return 200, {}


class FakePushService:
    def __init__(self, statuses):
        self.statuses = statuses           # endpoint -> status, or an exception to raise
        self.posts = []

    async def __call__(self, url, headers, body):
        self.posts.append((url, headers, body))
        answer = self.statuses[url]
        if isinstance(answer, Exception):
            raise answer
        return answer


def _row(**extra):
    return {"id": 41, "session_id": 7, "title": SECRET_TITLE, "text": SECRET_TEXT,
            "kind": "report", **extra}


def test_two_subscriptions_two_posts_and_report():
    core = FakeCore(_row(), [_sub(1, "https://a.push.example/1"),
                             _sub(2, "https://b.push.example/2"),
                             _sub(3, "https://c.push.example/3")])
    service = FakePushService({"https://a.push.example/1": 201,
                               "https://b.push.example/2": 410,
                               "https://c.push.example/3": 500})
    sender = push.PushSender(core, service, KEYS)
    assert asyncio.run(sender.run_once()) == 3
    assert [p[0] for p in service.posts] == ["https://a.push.example/1",
                                             "https://b.push.example/2",
                                             "https://c.push.example/3"]
    assert core.calls[-1] == ("POST", "/api/outbox/41/pushed",
                              {"ok": [1], "gone": [2], "failed": [3]})
    _, headers, body = service.posts[0]
    assert headers["TTL"] == "3600" and headers["Content-Encoding"] == "aes128gcm"
    assert headers["Topic"] == "session-7" and headers["Urgency"] == "normal"
    assert headers["Authorization"].startswith("vapid t=") and f"k={AS_PUBLIC}" in \
        headers["Authorization"]
    assert json.loads(_decrypt(body, UA_PRIVATE, AUTH)) == {
        "title": SECRET_TITLE, "body": SECRET_TEXT, "url": "/sessions/7", "kind": "report",
        "session_id": 7}


def test_a_202_is_ok_a_404_is_gone_and_a_raising_post_failed():
    core = FakeCore(_row(), [_sub(1, "https://a.push.example/1"),
                             _sub(2, "https://b.push.example/2"),
                             _sub(3, "https://c.push.example/3")])
    service = FakePushService({"https://a.push.example/1": 202,
                               "https://b.push.example/2": 404,
                               "https://c.push.example/3": OSError("boom")})
    asyncio.run(push.PushSender(core, service, KEYS).run_once())
    assert core.calls[-1][2] == {"ok": [1], "gone": [2], "failed": [3]}


def test_nothing_to_push_posts_nothing():
    core = FakeCore(None)
    service = FakePushService({})
    assert asyncio.run(push.PushSender(core, service, KEYS).run_once()) == 0
    assert service.posts == [] and core.calls == [("POST", "/api/outbox/push/claim", {})]


def test_urgency_high_for_needs_input():
    for kind, urgency in (("needs_input", "high"), ("failed", "high"),
                          ("machine_down", "high"), ("report", "normal"),
                          ("machine_back", "normal")):
        core = FakeCore(_row(kind=kind), [_sub(1, "https://a.push.example/1")])
        service = FakePushService({"https://a.push.example/1": 201})
        asyncio.run(push.PushSender(core, service, KEYS).run_once())
        assert service.posts[0][1]["Urgency"] == urgency, kind


def test_a_machine_notice_opens_the_machines_page_and_has_no_topic():
    core = FakeCore(_row(session_id=None, kind="machine_down"),
                    [_sub(1, "https://a.push.example/1")])
    service = FakePushService({"https://a.push.example/1": 201})
    asyncio.run(push.PushSender(core, service, KEYS).run_once())
    _, headers, body = service.posts[0]
    assert "Topic" not in headers
    sent = json.loads(_decrypt(body, UA_PRIVATE, AUTH))
    assert sent["url"] == "/machines" and sent["session_id"] is None


def test_the_test_push_opens_settings_and_only_a_short_own_path_is_taken():
    from wm_panel import shim

    assert json.loads(push.payload(shim.TEST_PUSH))["url"] == "/settings"
    for bad in ("https://evil.example/x", "//evil.example/x", "/" + "a" * 64, 7, None):
        assert json.loads(push.payload(_row(url=bad)))["url"] == "/sessions/7", bad
    assert json.loads(push.payload(_row(session_id=None, url="//x")))["url"] == "/machines"


def test_payload_under_3kb_and_body_cut_200():
    # Four-octet characters everywhere: the worst case for the byte bound.
    row = _row(title="\U0001f600" * 5000, text="\U0001f600" * 5000, kind="k" * 500)
    data = push.payload(row)
    assert len(data) <= 3 * 1024
    sent = json.loads(data)
    assert sent["body"] == "\U0001f600" * 200 and sent["title"] == "\U0001f600" * 200
    assert json.loads(push.payload(_row(text="x" * 201)))["body"] == "x" * 200


def test_no_keys_never_starts(monkeypatch):
    core = FakeCore(_row(), [_sub(1, "https://a.push.example/1")])
    service = FakePushService({"https://a.push.example/1": 201})
    stop = asyncio.Event()
    asyncio.run(asyncio.wait_for(push.PushSender(core, service, None).run(stop), 1))
    assert core.calls == [] and service.posts == []

    monkeypatch.setattr(config, "VAPID_PUBLIC_KEY", "")
    monkeypatch.setattr(config, "VAPID_PRIVATE_KEY", AS_PRIVATE)
    assert push.keys_from_config() is None
    monkeypatch.setattr(config, "VAPID_PUBLIC_KEY", UA_PUBLIC)       # not this key's pair
    assert push.keys_from_config() is None
    monkeypatch.setattr(config, "VAPID_PUBLIC_KEY", AS_PUBLIC)
    monkeypatch.setattr(config, "VAPID_SUBJECT", "https://agents.example")
    assert push.keys_from_config() == KEYS


def test_core_down_backs_off_without_raising():
    core = FakeCore(down=True)
    sender = push.PushSender(core, FakePushService({}), KEYS, interval=0.01)

    async def body():
        stop = asyncio.Event()
        task = asyncio.create_task(sender.run(stop))
        await asyncio.sleep(0.5)
        stop.set()
        await asyncio.wait_for(task, 1)          # ends on stop, never raised

    asyncio.run(body())
    # 0.01 + 0.02 + 0.04 + 0.08 + 0.16 > 0.3: without the backoff it would be ~50 calls.
    assert 3 <= len(core.calls) <= 7


def test_a_pushed_row_is_followed_by_the_next_claim_at_once():
    core = FakeCore(_row(), [_sub(1, "https://a.push.example/1")])
    core.claims.append({"notification": _row(id=42), "subscriptions": [
        _sub(1, "https://a.push.example/1")]})
    service = FakePushService({"https://a.push.example/1": 201})
    sender = push.PushSender(core, service, KEYS, interval=30)

    async def body():
        stop = asyncio.Event()
        task = asyncio.create_task(sender.run(stop))
        await asyncio.sleep(0.3)
        stop.set()
        await asyncio.wait_for(task, 1)

    asyncio.run(body())
    assert [c[1] for c in core.calls] == [
        "/api/outbox/push/claim", "/api/outbox/41/pushed",
        "/api/outbox/push/claim", "/api/outbox/42/pushed", "/api/outbox/push/claim"]


def test_logs_have_no_payload(caplog):
    caplog.set_level(logging.DEBUG)
    endpoint = "https://a.push.example/subscription-path-token"
    core = FakeCore(_row(), [_sub(1, endpoint), _sub(2, "https://b.push.example/x")])
    service = FakePushService({endpoint: 500, "https://b.push.example/x": OSError(endpoint)})
    asyncio.run(push.PushSender(core, service, KEYS).run_once())
    text = caplog.text
    assert "pushed notification 41" in text and "500" in text
    for secret in (SECRET_TITLE, SECRET_TEXT, "push.example", "subscription-path-token",
                   UA_PUBLIC, AUTH, AS_PRIVATE):
        assert secret not in text


def test_the_body_is_the_quote_when_the_meaning_line_is_empty():
    assert json.loads(push.payload(_row(text="", quote="Which one?")))["body"] == "Which one?"
    assert json.loads(push.payload(_row(text="", quote="q" * 300)))["body"] == "q" * 200
    assert json.loads(push.payload(_row(text="Meaning.", quote="Which one?")))["body"] == "Meaning."
