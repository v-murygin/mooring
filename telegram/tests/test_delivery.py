"""The delivery loop: core's notification outbox -> the owner's chat.

Core is a real loopback double (`fake_core`); Telegram is the `tg` recorder, so
nothing here reaches api.telegram.org.
"""

import http.client
import io
import json
import urllib.error

import pytest

from wm_telegram import delivery
from wm_telegram.core import Core, CoreDown
from wm_telegram.delivery import build_keyboard, build_message_text

CHAT_ID = 449918
LONG = "x" * 6000


def row(nid=7, **fields):
    base = {"id": nid, "title": "T", "text": "x", "facts": [], "buttons": [],
            "callbacks": [], "silent": False}
    base.update(fields)
    return base


def serve(fake_core, *rows):
    """Core answers each claim with the next row, then with no row at all."""
    pending = list(rows)

    def router(method, path, body):
        if (method, path) == ("POST", "/api/outbox/claim"):
            return 200, {"notification": pending.pop(0) if pending else None}
        return None

    fake_core.router = router


def http_error(code, body=b"{}"):
    return urllib.error.HTTPError("https://api.telegram.org/bot/sendMessage", code,
                                  "err", None, io.BytesIO(body))


def run(fake_core, tg, passes=1, log=None, core=None):
    """Run the loop for `passes` sleeps; returns the recorded sleeps."""
    sleeps = []
    delivery.delivery_loop(
        core or Core(fake_core.url, "tok"), tg, CHAT_ID,
        lambda: len(sleeps) >= passes,
        sleep_fn=sleeps.append,
        log=(log.append if log is not None else lambda _m: None),
    )
    return sleeps


def paths(fake_core):
    return [(m, p) for m, p, _ in fake_core.calls]


# --- delivery ---

def test_a_platform_row_is_claimed_delivered_with_its_message_id(fake_core, tg):
    serve(fake_core, row(7))
    sleeps = run(fake_core, tg)
    assert ("POST", "/api/outbox/7/delivered", {"telegram_message_id": 100}) in fake_core.calls
    assert sleeps == [delivery.SEND_GAP_SECONDS]
    assert fake_core.headers[0]["Authorization"] == "Bearer tok"


def test_an_empty_claim_sleeps_the_poll_interval(fake_core, tg):
    serve(fake_core)
    assert run(fake_core, tg) == [delivery.POLL_SECONDS]
    assert tg.sent() == []


def test_a_failed_send_releases_the_row(fake_core, tg):
    serve(fake_core, row(7))
    tg.fail_with = urllib.error.URLError("down")
    run(fake_core, tg)
    assert ("POST", "/api/outbox/7/release", None) in fake_core.calls
    assert not any(p.endswith("/delivered") for _, p in paths(fake_core))


def test_a_failed_send_sleeps_before_the_next_claim(fake_core, tg):
    serve(fake_core, row(7), row(8))
    tg.fail_with = urllib.error.URLError("down")
    sleeps = run(fake_core, tg)
    assert sleeps == [delivery.POLL_SECONDS]
    assert paths(fake_core).count(("POST", "/api/outbox/claim")) == 1


def test_a_429_sleeps_what_telegram_asked(fake_core, tg):
    serve(fake_core, row(7))
    tg.fail_with = http_error(429, b'{"ok":false,"parameters":{"retry_after":7}}')
    assert run(fake_core, tg) == [7]


def test_a_429_without_retry_after_sleeps_the_poll_interval(fake_core, tg):
    serve(fake_core, row(7))
    tg.fail_with = http_error(429, b"not json")
    assert run(fake_core, tg) == [delivery.POLL_SECONDS]


def test_a_permanently_refused_row_does_not_block_the_next_one(fake_core, tg):
    serve(fake_core, *[row(7)] * delivery.SEND_ATTEMPTS, row(8))
    tg.fail_next(http_error(400), delivery.SEND_ATTEMPTS)
    log = []
    run(fake_core, tg, passes=delivery.SEND_ATTEMPTS + 1, log=log)
    releases = [p for _, p in paths(fake_core) if p.endswith("/release")]
    assert releases == ["/api/outbox/7/release"] * (delivery.SEND_ATTEMPTS - 1)
    assert ("POST", "/api/outbox/8/delivered", {"telegram_message_id": 100}) in fake_core.calls
    assert [c for c in fake_core.calls if c[1].endswith("/refused")] == [
        ("POST", "/api/outbox/7/refused", None)
    ]
    assert any("#7 refused after" in line for line in log)


def test_a_refused_mark_that_fails_is_logged_and_the_loop_goes_on(fake_core, tg):
    serve(fake_core, *[row(7)] * delivery.SEND_ATTEMPTS, row(8))
    fake_core.reply("POST", "/api/outbox/7/refused", 503, {"ok": False, "db": "down"})
    tg.fail_next(http_error(400), delivery.SEND_ATTEMPTS)
    log = []
    run(fake_core, tg, passes=delivery.SEND_ATTEMPTS + 1, log=log)
    assert any(line.startswith("outbox refused mark failed for #7") for line in log)
    assert ("POST", "/api/outbox/8/delivered", {"telegram_message_id": 100}) in fake_core.calls


def test_a_success_resets_the_failure_count(fake_core, tg):
    n = delivery.SEND_ATTEMPTS - 1
    serve(fake_core, *[row(7)] * n, row(7), *[row(7)] * n)
    tg.fail_next(http_error(400), n)
    run(fake_core, tg, passes=n + 1)
    tg.fail_next(http_error(400), n)
    run(fake_core, tg, passes=n)
    releases = [p for _, p in paths(fake_core) if p.endswith("/release")]
    assert len(releases) == 2 * n


def _transient_failures():
    return [urllib.error.URLError("down"), TimeoutError("timed out"),
            ConnectionResetError("reset"), http.client.IncompleteRead(b""),
            http_error(502), http_error(503), http_error(429, b"not json"),
            http_error(401), http_error(403), http_error(404),
            json.JSONDecodeError("garbled", "<html>", 0)]


def test_an_outage_of_many_failed_sends_then_recovery_delivers_the_row(fake_core, tg):
    failures = _transient_failures() * delivery.SEND_ATTEMPTS
    serve(fake_core, *[row(7)] * len(failures), row(7))
    tg._failures = list(failures)
    log = []
    run(fake_core, tg, passes=len(failures) + 1, log=log)
    releases = [p for _, p in paths(fake_core) if p.endswith("/release")]
    assert releases == ["/api/outbox/7/release"] * len(failures)
    assert ("POST", "/api/outbox/7/delivered", {"telegram_message_id": 100}) in fake_core.calls
    assert not any("refused after" in line for line in log)
    assert not any(p.endswith("/refused") for _, p in paths(fake_core))


def test_a_transient_failure_between_refusals_is_not_counted(fake_core, tg):
    n = delivery.SEND_ATTEMPTS
    serve(fake_core, *[row(7)] * (n + 1))
    tg._failures = [http_error(400)] * (n - 1) + [urllib.error.URLError("down"), http_error(400)]
    log = []
    run(fake_core, tg, passes=n + 1, log=log)
    releases = [p for _, p in paths(fake_core) if p.endswith("/release")]
    assert releases == ["/api/outbox/7/release"] * n
    assert "#7 refused after" in log[-1]


@pytest.mark.parametrize("err", [http_error(401), http_error(403),
                                 json.JSONDecodeError("garbled", "<html>", 0)],
                         ids=["401", "403", "garbled-200"])
def test_a_chat_wide_or_garbled_failure_then_recovery_delivers_the_row_and_never_marks_it(
        fake_core, tg, err):
    n = delivery.SEND_ATTEMPTS * 3
    serve(fake_core, *[row(7)] * (n + 1))
    tg.fail_next(err, n)
    log = []
    run(fake_core, tg, passes=n + 1, log=log)
    releases = [p for _, p in paths(fake_core) if p.endswith("/release")]
    assert releases == ["/api/outbox/7/release"] * n
    assert ("POST", "/api/outbox/7/delivered", {"telegram_message_id": 100}) in fake_core.calls
    assert not any(p.endswith("/refused") for _, p in paths(fake_core))


@pytest.mark.parametrize("answer", [None, {}, {"message_id": None}, True])
def test_a_200_without_a_result_is_released_uncounted_then_delivered(fake_core, tg, answer):
    n = delivery.SEND_ATTEMPTS * 2
    serve(fake_core, *[row(7)] * (n + 1))
    real_send = tg.send_message
    garbled = [answer] * n

    def send_message(*args, **kwargs):
        real = real_send(*args, **kwargs)
        return garbled.pop(0) if garbled else real

    tg.send_message = send_message
    log = []
    run(fake_core, tg, passes=n + 1, log=log)
    releases = [p for _, p in paths(fake_core) if p.endswith("/release")]
    assert releases == ["/api/outbox/7/release"] * n
    assert log[0] == "outbox send failed for #7, will retry: GarbledAnswer"
    assert ("POST", "/api/outbox/7/delivered", {"telegram_message_id": 100 + n}) in fake_core.calls
    assert not any(p.endswith("/refused") for _, p in paths(fake_core))


CHAT_NOT_FOUND = b'{"ok":false,"error_code":400,"description":"Bad Request: chat not found"}'


@pytest.mark.parametrize("err", [
    http_error(400), http_error(413), KeyError("url"),
    http_error(400, b'{"ok":false,"description":"Bad Request: message is too long"}'),
    http_error(400, b"not json"), http_error(413, CHAT_NOT_FOUND)])
def test_a_4xx_and_an_error_on_the_row_are_refusals(err):
    assert delivery._is_refusal(err)


def test_a_400_chat_not_found_is_chat_wide_and_never_marks_the_row(fake_core, tg):
    assert not delivery._is_refusal(http_error(400, CHAT_NOT_FOUND))
    n = delivery.SEND_ATTEMPTS * 3
    serve(fake_core, *[row(7)] * (n + 1))
    tg._failures = [http_error(400, CHAT_NOT_FOUND) for _ in range(n)]
    log = []
    run(fake_core, tg, passes=n + 1, log=log)
    releases = [p for _, p in paths(fake_core) if p.endswith("/release")]
    assert releases == ["/api/outbox/7/release"] * n
    assert ("POST", "/api/outbox/7/delivered", {"telegram_message_id": 100}) in fake_core.calls
    assert not any(p.endswith("/refused") for _, p in paths(fake_core))
    assert not any("refused" in line for line in log)


@pytest.mark.parametrize("err", _transient_failures())
def test_transport_chat_wide_and_garbled_failures_are_not_refusals(err):
    assert not delivery._is_refusal(err)


# --- keyboard ---

def test_url_buttons_and_answer_buttons_render_as_one_inline_keyboard():
    kb = build_keyboard([{"text": "Open", "url": "https://h/sessions/3"}],
                        [{"text": "Allow", "data": "ans:3:1:0"},
                         {"text": "Deny", "data": "ans:3:1:2"}], session_id=3)
    assert kb == {"inline_keyboard": [[{"text": "Allow", "callback_data": "ans:3:1:0"}],
                                      [{"text": "Deny", "callback_data": "ans:3:1:2"}],
                                      [{"text": "Details", "callback_data": "sc:3"},
                                       {"text": "Open", "url": "https://h/sessions/3"}]]}
    assert build_keyboard([], []) is None


def test_a_session_row_gets_details_beside_open(fake_core, tg):
    serve(fake_core, row(7, session_id=3, buttons=[{"text": "Open", "url": "https://h/sessions/3"}]))
    run(fake_core, tg)
    assert tg.sent()[0]["reply_markup"] == {"inline_keyboard": [
        [{"text": "Details", "callback_data": "sc:3"},
         {"text": "Open", "url": "https://h/sessions/3"}]]}


def test_a_row_without_a_session_has_no_details(fake_core, tg):
    serve(fake_core, row(7, session_id=None, buttons=[{"text": "Open", "url": "https://h/m/1"}]))
    run(fake_core, tg)
    assert tg.sent()[0]["reply_markup"] == {"inline_keyboard": [
        [{"text": "Open", "url": "https://h/m/1"}]]}


def test_a_refused_keyboard_falls_back_without_details(fake_core, tg):
    serve(fake_core, row(7, session_id=3, buttons=[{"text": "Open", "url": "https://localhost/x"}]))
    tg.fail_with = http_error(400, b'{"description":"BUTTON_URL_INVALID"}')
    run(fake_core, tg)
    first, second = tg.sent()
    assert first["reply_markup"]["inline_keyboard"][0][0]["callback_data"] == "sc:3"
    assert second["reply_markup"] is None
    assert "Details" not in second["text"]


def test_a_refused_button_url_is_resent_without_buttons(fake_core, tg):
    serve(fake_core, row(7, buttons=[{"text": "Open", "url": "https://localhost/x"}]))
    tg.fail_with = http_error(400, b'{"description":"BUTTON_URL_INVALID"}')
    run(fake_core, tg)
    first, second = tg.sent()
    assert first["reply_markup"] is not None
    assert second["reply_markup"] is None
    assert ("Telegram refused this message's buttons, so their links are listed instead."
            in second["text"])
    assert "<b>Link</b>\nOpen - https://localhost/x" in second["text"]
    assert ("POST", "/api/outbox/7/delivered", {"telegram_message_id": 100}) in fake_core.calls


def test_a_400_on_a_row_without_buttons_is_released(fake_core, tg):
    serve(fake_core, row(7))
    tg.fail_with = http_error(400)
    run(fake_core, tg)
    assert len(tg.sent()) == 1
    assert ("POST", "/api/outbox/7/release", None) in fake_core.calls


def test_a_row_with_buttons_has_no_link_preview(fake_core, tg):
    serve(fake_core, row(7, buttons=[{"text": "Open", "url": "https://h/s/1"}]))
    run(fake_core, tg)
    assert tg.sent()[0]["link_preview"] is False


def test_a_row_without_buttons_keeps_link_previews(fake_core, tg):
    serve(fake_core, row(7, text="https://example.com"))
    run(fake_core, tg)
    assert tg.sent()[0]["link_preview"] is True
    assert tg.sent()[0]["silent"] is False


def test_a_silent_row_is_sent_without_a_sound(fake_core, tg):
    serve(fake_core, row(7, silent=True))
    run(fake_core, tg)
    assert tg.sent()[0]["silent"] is True


def test_the_message_goes_to_the_owner_chat_as_html(fake_core, tg):
    serve(fake_core, row(7))
    run(fake_core, tg)
    sent = tg.sent()[0]
    assert sent["chat_id"] == CHAT_ID
    assert sent["parse_mode"] == "HTML"


# --- text ---

def test_a_fact_with_no_equals_is_plain_prose(fake_core, tg):
    serve(fake_core, row(7, title="t", text="b", facts=["just a sentence"]))
    run(fake_core, tg)
    assert tg.sent()[0]["text"].endswith("\n\njust a sentence")


def test_a_hostile_title_and_fact_are_escaped(fake_core, tg):
    serve(fake_core, row(7, title="<b>pwn</b>", text="a & b",
                         facts=["<i>L</i>=<script>x</script>"]))
    run(fake_core, tg)
    text = tg.sent()[0]["text"]
    assert "<script>" not in text
    assert "&lt;b&gt;pwn&lt;/b&gt;" in text
    assert "a &amp; b" in text
    assert "<b>&lt;i&gt;L&lt;/i&gt;</b>\n&lt;script&gt;x&lt;/script&gt;" in text


def test_rendered_text_carries_the_title_and_one_block_per_fact(fake_core, tg):
    serve(fake_core, row(7, title="Done", text="body", facts=["Plan=p", "Risk=r"]))
    run(fake_core, tg)
    assert tg.sent()[0]["text"] == "<b>Done</b>\n\nbody\n\n<b>Plan</b>\np\n\n<b>Risk</b>\nr"


# --- failure rules ---

def test_an_ack_failure_leaves_the_row_claimed_rather_than_releasing_it(
        fake_core, tg, monkeypatch):
    # The send already succeeded - the owner has the message. Releasing here
    # instead of logging is the one path that would resend it.
    serve(fake_core, row(7))
    core = Core(fake_core.url, "tok")

    def down(_nid, _mid):
        raise CoreDown("POST /api/outbox/7/delivered: connection refused")

    monkeypatch.setattr(core, "delivered", down)
    log = []
    run(fake_core, tg, log=log, core=core)
    assert len(tg.sent()) == 1
    assert any("ack failed for #7" in line for line in log)
    assert not any(p.endswith("/release") for _, p in paths(fake_core))


def test_a_release_failure_after_a_failed_send_is_logged_and_the_loop_sleeps(
        fake_core, tg, monkeypatch):
    serve(fake_core, row(7))
    core = Core(fake_core.url, "tok")

    def down(_nid):
        raise CoreDown("POST /api/outbox/7/release: connection refused")

    monkeypatch.setattr(core, "release", down)
    tg.fail_with = urllib.error.URLError("x")
    log = []
    sleeps = run(fake_core, tg, log=log, core=core)
    assert any("release failed for #7" in line for line in log)
    assert sleeps == [delivery.POLL_SECONDS]


def test_a_core_down_on_the_claim_sleeps_and_continues(fake_core, tg, monkeypatch):
    core = Core(fake_core.url, "tok")
    real_claim, calls = core.claim, {"n": 0}

    def flaky():
        calls["n"] += 1
        if calls["n"] == 1:
            raise CoreDown("POST /api/outbox/claim: connection refused")
        return real_claim()

    monkeypatch.setattr(core, "claim", flaky)
    serve(fake_core, row(7, title="after the outage"))
    log = []
    sleeps = run(fake_core, tg, passes=2, log=log, core=core)
    assert calls["n"] == 2
    assert sleeps == [delivery.POLL_SECONDS, delivery.SEND_GAP_SECONDS]
    assert any("claim error" in line for line in log)
    assert tg.sent()[0]["text"].startswith("<b>after the outage</b>")


def test_an_unreachable_core_never_raises_out_of_the_loop(fake_core, tg):
    fake_core.stop()
    sleeps = run(fake_core, tg, passes=2)
    assert tg.sent() == []
    assert sleeps == [delivery.POLL_SECONDS] * 2


def test_a_refusal_on_the_claim_backs_off_rather_than_killing_the_thread(fake_core, tg):
    fake_core.router = lambda method, path, body: (401, {"detail": "unauthorized"})
    log = []
    run(fake_core, tg, log=log)
    assert tg.sent() == []
    assert any("claim error" in line for line in log)


def test_log_lines_never_carry_the_message_text(fake_core, tg):
    serve(fake_core, row(7, title="SECRET-TITLE", text="SECRET-BODY"))
    tg.fail_with = urllib.error.URLError("SECRET-BODY")
    log = []
    run(fake_core, tg, log=log)
    assert log and not any("SECRET" in line for line in log)


def test_a_string_chat_id_is_coerced_once(fake_core, tg):
    serve(fake_core, row(7))
    delivery.delivery_loop(Core(fake_core.url, "tok"), tg, str(CHAT_ID),
                           lambda: bool(tg.sent()), sleep_fn=lambda _s: None,
                           log=lambda _m: None)
    assert tg.sent()[0]["chat_id"] == CHAT_ID


# --- the size guard ---

def _balanced(text):
    return text.count("<b>") == text.count("</b>")


def test_an_ordinary_message_is_not_touched():
    out = build_message_text("Done", "add russian", ["Plan=short", "Risk=low"])
    assert "(cut" not in out
    assert "short" in out and "low" in out


def test_an_oversized_message_is_brought_under_the_cap():
    out = build_message_text("Done", "add russian", [f"Plan={LONG}", "Risk=low"])
    assert len(out) <= delivery.MESSAGE_LIMIT
    # Trimming values rather than the rendered string: a cut taken on the
    # assembled text can land inside a tag and Telegram 400s on malformed HTML.
    assert _balanced(out)


def test_the_longest_fact_gives_way_and_the_others_survive_whole():
    out = build_message_text("Done", "add russian",
                             [f"Plan={LONG}", "Risk=needs the owner's eyes"])
    assert "needs the owner's eyes" in out
    assert len(out) <= delivery.MESSAGE_LIMIT


def test_one_marker_and_not_a_row_of_them():
    out = build_message_text("t", "s", [f"Plan={LONG}", f"Risk={LONG}", f"More={LONG}"])
    assert out.count("(cut)") == out.count("...") <= 3
    assert " ... (cut) ... (cut)" not in out
    assert len(out) <= delivery.MESSAGE_LIMIT


def test_a_message_with_no_facts_to_give_trims_the_subject_instead():
    out = build_message_text("t", LONG)
    assert len(out) <= delivery.MESSAGE_LIMIT
    assert _balanced(out)
    assert out.endswith("(cut)")


def test_the_guard_holds_at_any_size():
    for multiplier in (1, 2, 10, 100):
        out = build_message_text(
            "Done", "add russian",
            [f"Plan={'p' * 2400 * multiplier}", f"Risk={'r' * 1300}"])
        assert len(out) <= delivery.MESSAGE_LIMIT, multiplier
        assert _balanced(out), multiplier


def test_a_custom_limit_is_honoured():
    out = build_message_text("t", "s", [f"Plan={'p' * 500}"], limit=200)
    assert len(out) <= 200


def test_retry_after_reads_only_a_429_body():
    assert delivery._retry_after(http_error(429, json.dumps(
        {"parameters": {"retry_after": 3}}).encode())) == 3
    assert delivery._retry_after(http_error(500, b'{"parameters":{"retry_after":3}}')) is None
    assert delivery._retry_after(ValueError("x")) is None


@pytest.mark.parametrize("body", [b"", b"[]", b'{"parameters":{"retry_after":"x"}}'])
def test_retry_after_ignores_a_malformed_body(body):
    assert delivery._retry_after(http_error(429, body)) is None
