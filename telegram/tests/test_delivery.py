"""The delivery loop: core's notification outbox -> the chat of each delivery.

Core is a real loopback double (`fake_core`); Telegram is the `tg` recorder, so
nothing here reaches api.telegram.org.
"""

import http.client
import io
import json
import re
import urllib.error

import pytest
import worlds
from fake_core import Topics

from wm_telegram import delivery, tgapi
from wm_telegram.core import Core, CoreDown, CoreRefused
from wm_telegram.delivery import build_keyboard, build_message_text
from wm_telegram.holder import BotHolder

CHAT_ID = 449918
OTHER_CHAT = 31337
LONG = "x" * 6000


def row(nid=7, **fields):
    base = {"id": nid, "chat_id": CHAT_ID, "title": "T", "text": "x", "facts": [],
            "buttons": [], "callbacks": [], "silent": False, "quote": None, "thread_step": None,
            "thread_message_id": None}
    base.update(fields)
    return base


def serve(fake_core, *rows, fallback=None):
    """Core answers each claim with the next row, then with no row at all; every other path
    goes to `fallback` (e.g. `Topics().route`) when one is given."""
    pending = list(rows)

    def router(method, path, body):
        if (method, path) == ("POST", "/api/outbox/claim"):
            return 200, {"notification": pending.pop(0) if pending else None}
        return fallback(method, path, body) if fallback is not None else None

    fake_core.router = router


def http_error(code, body=b"{}"):
    return urllib.error.HTTPError("https://api.telegram.org/bot/sendMessage", code,
                                  "err", None, io.BytesIO(body))


def holding(tg):
    """A holder whose bot is the `tg` recorder."""
    held = BotHolder(make_client=lambda _token: tg)
    held.swap("7000001:" + "A" * 35, 7000001, 1)
    return held


def run(fake_core, tg, passes=1, log=None, core=None, topics=False):
    """Run the loop for `passes` sleeps; returns the recorded sleeps. `topics` runs a bot with
    topic mode on. The loop's clock is the sum of the sleeps so far."""
    sleeps = []
    held = holding(tg)
    if topics:
        held.set_profile(True, "mooring_test_bot")
    delivery.delivery_loop(
        core or Core(fake_core.url, "tok"), held,
        lambda: len(sleeps) >= passes,
        sleep_fn=sleeps.append,
        log=(log.append if log is not None else lambda _m: None),
        clock=lambda: sum(sleeps),
    )
    return sleeps


def acked(nid, message_id, chat=CHAT_ID):
    """The delivered ack of row `nid` that ended on `message_id`."""
    return ("POST", f"/api/outbox/{nid}/delivered",
            {"chat_id": chat, "telegram_message_id": message_id})


def paths(fake_core):
    return [(m, p) for m, p, _ in fake_core.calls]


# --- delivery ---

def test_a_platform_row_is_claimed_delivered_with_its_message_id(fake_core, tg):
    serve(fake_core, row(7))
    sleeps = run(fake_core, tg)
    assert acked(7, 100) in fake_core.calls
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
    assert ("POST", "/api/outbox/7/release", {"chat_id": CHAT_ID}) in fake_core.calls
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
    assert acked(8, 100) in fake_core.calls
    assert [c for c in fake_core.calls if c[1].endswith("/refused")] == [
        ("POST", "/api/outbox/7/refused", {"chat_id": CHAT_ID})
    ]
    assert any("#7 refused after" in line for line in log)


def test_a_refused_mark_that_fails_is_logged_and_the_loop_goes_on(fake_core, tg):
    serve(fake_core, *[row(7)] * delivery.SEND_ATTEMPTS, row(8))
    fake_core.reply("POST", "/api/outbox/7/refused", 503, {"ok": False, "db": "down"})
    tg.fail_next(http_error(400), delivery.SEND_ATTEMPTS)
    log = []
    run(fake_core, tg, passes=delivery.SEND_ATTEMPTS + 1, log=log)
    assert any(line.startswith("outbox refused mark failed for #7") for line in log)
    assert acked(8, 100) in fake_core.calls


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
            http_error(401), http_error(404),
            json.JSONDecodeError("garbled", "<html>", 0)]


def test_an_outage_of_many_failed_sends_then_recovery_delivers_the_row(fake_core, tg):
    failures = _transient_failures() * delivery.SEND_ATTEMPTS
    serve(fake_core, *[row(7)] * len(failures), row(7))
    tg._failures = list(failures)
    log = []
    run(fake_core, tg, passes=len(failures) + 1, log=log)
    releases = [p for _, p in paths(fake_core) if p.endswith("/release")]
    assert releases == ["/api/outbox/7/release"] * len(failures)
    assert acked(7, 100) in fake_core.calls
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


@pytest.mark.parametrize("err", [http_error(401), http_error(404),
                                 json.JSONDecodeError("garbled", "<html>", 0)],
                         ids=["401", "404", "garbled-200"])
def test_a_bot_wide_or_garbled_failure_then_recovery_delivers_the_row_and_never_marks_it(
        fake_core, tg, err):
    n = delivery.SEND_ATTEMPTS * 3
    serve(fake_core, *[row(7)] * (n + 1))
    tg.fail_next(err, n)
    log = []
    run(fake_core, tg, passes=n + 1, log=log)
    releases = [p for _, p in paths(fake_core) if p.endswith("/release")]
    assert releases == ["/api/outbox/7/release"] * n
    assert acked(7, 100) in fake_core.calls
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
    assert acked(7, 100 + n) in fake_core.calls
    assert not any(p.endswith("/refused") for _, p in paths(fake_core))


CHAT_NOT_FOUND = b'{"ok":false,"error_code":400,"description":"Bad Request: chat not found"}'
BLOCKED = b'{"ok":false,"description":"Forbidden: bot was blocked by the user"}'


@pytest.mark.parametrize("err", [
    http_error(400), http_error(413), KeyError("url"),
    http_error(400, b'{"ok":false,"description":"Bad Request: message is too long"}'),
    http_error(400, b"not json"), http_error(413, CHAT_NOT_FOUND)])
def test_a_4xx_and_an_error_on_the_row_are_refusals(err):
    assert delivery._verdict(err) == "count"


@pytest.mark.parametrize("err", [
    http_error(403, BLOCKED), http_error(403), http_error(400, CHAT_NOT_FOUND)],
    ids=["blocked", "403", "not-found"])
def test_a_chat_telegram_refuses_refuses_its_delivery_at_once(fake_core, tg, err):
    assert delivery._verdict(err) == "refuse"
    serve(fake_core, row(7), row(8))
    tg.fail_next(err, 1)
    log = []
    run(fake_core, tg, passes=2, log=log)
    assert [c for c in fake_core.calls if c[1].endswith(("/refused", "/release"))] == [
        ("POST", "/api/outbox/7/refused", {"chat_id": CHAT_ID})]
    assert acked(8, 100) in fake_core.calls
    assert log[0] == f"outbox row #7 refused: Telegram refuses the chat (HTTPError {err.code})"


@pytest.mark.parametrize("err", [http_error(400, CHAT_NOT_FOUND), http_error(403)],
                         ids=["not-found", "blocked"])
def test_a_chat_refused_on_the_edit_path_refuses_at_once(fake_core, tg, err):
    # the edit reads the 400 body for "not modified" before the loop looks at it
    serve(fake_core, step(7, "progress"))
    tg.edit_fail_next(err, 1)
    run(fake_core, tg)
    assert [c for c in fake_core.calls if c[1].endswith(("/refused", "/release"))] == [
        ("POST", "/api/outbox/7/refused", {"chat_id": CHAT_ID})]


def test_a_chat_not_found_on_the_real_edit_path_reads_the_body_once(monkeypatch):
    api = tgapi.TelegramApi("t")

    def post(method, payload):
        raise http_error(400, CHAT_NOT_FOUND)

    monkeypatch.setattr(api, "_post", post)
    with pytest.raises(urllib.error.HTTPError) as raised:
        api.edit_message(CHAT_ID, 55, "x")
    assert delivery._verdict(raised.value) == "refuse"


def test_a_blocked_chat_never_stops_another_chat_receiving(fake_core, tg):
    blocked = http_error(403, BLOCKED)
    serve(fake_core, row(7), row(7, chat_id=OTHER_CHAT), row(8), row(8, chat_id=OTHER_CHAT))
    real_send = tg.send_message

    def send_message(chat_id, *args, **kwargs):
        if chat_id == CHAT_ID:
            tg.calls.append(("send_message", {"chat_id": chat_id}))
            raise blocked
        return real_send(chat_id, *args, **kwargs)

    tg.send_message = send_message
    run(fake_core, tg, passes=4)
    answers = ("/refused", "/release", "/delivered")
    assert [c for c in fake_core.calls if c[1].endswith(answers)] == [
        ("POST", "/api/outbox/7/refused", {"chat_id": CHAT_ID}),
        acked(7, 100, chat=OTHER_CHAT),
        ("POST", "/api/outbox/8/refused", {"chat_id": CHAT_ID}),
        acked(8, 101, chat=OTHER_CHAT),
    ]


def test_refusals_are_counted_per_delivery(fake_core, tg):
    n = delivery.SEND_ATTEMPTS
    pairs = [row(7), row(7, chat_id=OTHER_CHAT)] * (n - 1)
    serve(fake_core, *pairs)
    tg.fail_next(http_error(400), len(pairs))
    run(fake_core, tg, passes=len(pairs))
    assert not any(p.endswith("/refused") for _, p in paths(fake_core))


@pytest.mark.parametrize("err", _transient_failures())
def test_transport_bot_wide_and_garbled_failures_are_not_refusals(err):
    assert delivery._verdict(err) == "release"


# --- one message per action ---

GONE = b'{"ok":false,"description":"Bad Request: message to edit not found"}'
CANT_EDIT = b'{"ok":false,"description":"Bad Request: message can\'t be edited"}'


def step(nid, name, prior=55, **fields):
    return row(nid, thread_step=name, thread_message_id=prior, **fields)


def calls(tg, *names):
    return [(name, kw) for name, kw in tg.calls if name in names]


def test_first_sends(fake_core, tg):
    serve(fake_core, step(7, "first", prior=None, title="Updating MacBook to 0.6.0"))
    run(fake_core, tg)
    assert [name for name, _ in tg.calls] == ["send_message"]
    assert tg.sent()[0]["silent"] is False
    assert acked(7, 100) in fake_core.calls


def test_a_first_step_with_an_earlier_message_starts_it_over_at_the_bottom(fake_core, tg):
    """A new turn of a live status thread: the last turn's message goes, the new one is sent
    in its place at the bottom, with the row's own sound."""
    serve(fake_core, step(7, "first", prior=55, silent=True))
    run(fake_core, tg)
    assert [n for n, _ in tg.calls] == ["delete_message", "send_message"]
    assert tg.calls[0][1] == {"chat_id": CHAT_ID, "message_id": 55}
    assert tg.sent()[0]["silent"] is True
    assert acked(7, 100) in fake_core.calls


@pytest.mark.parametrize("name", ["progress", "final_ok", "final_fail"])
def test_a_step_with_no_message_to_change_sends(fake_core, tg, name):
    serve(fake_core, step(7, name, prior=None))
    run(fake_core, tg)
    assert [n for n, _ in tg.calls] == ["send_message"]
    assert acked(7, 100) in fake_core.calls


@pytest.mark.parametrize("name", ["progress", "final_ok"])
def test_progress_and_ok_edit(fake_core, tg, name):
    serve(fake_core, step(7, name, title="MacBook updated to 0.6.0",
                          text="The agent runs the new version."))
    run(fake_core, tg)
    assert tg.calls == [("edit_message", {
        "chat_id": CHAT_ID, "message_id": 55, "reply_markup": None,
        "text": "<b>MacBook updated to 0.6.0</b>\nThe agent runs the new version."})]
    assert acked(7, 55) in fake_core.calls


@pytest.mark.parametrize("description", [GONE, CANT_EDIT], ids=["not-found", "cannot-edit"])
@pytest.mark.parametrize("name", ["progress", "final_ok"])
def test_edit_refused_falls_back_to_send(fake_core, tg, name, description):
    serve(fake_core, step(7, name))
    tg.edit_fail_next(http_error(400, description), 1)
    run(fake_core, tg)
    assert [n for n, _ in tg.calls] == ["edit_message", "send_message"]
    # an edit makes no sound, so neither does the send that stands in for it
    assert tg.sent()[0]["silent"] is True
    assert acked(7, 100) in fake_core.calls


def test_an_edit_failing_otherwise_is_released_like_a_failed_send(fake_core, tg):
    serve(fake_core, step(7, "progress"))
    tg.edit_fail_next(urllib.error.URLError("down"), 1)
    run(fake_core, tg)
    assert [n for n, _ in tg.calls] == ["edit_message"]
    assert ("POST", "/api/outbox/7/release", {"chat_id": CHAT_ID}) in fake_core.calls


def test_not_modified_counts_as_delivered(fake_core, tg):
    serve(fake_core, step(7, "final_ok"))
    real_edit = tg.edit_message

    def not_modified(*args, **kwargs):
        real_edit(*args, **kwargs)
        # what TelegramApi.edit_message answers to "message is not modified"

    tg.edit_message = not_modified
    run(fake_core, tg)
    assert [n for n, _ in tg.calls] == ["edit_message"]
    assert acked(7, 55) in fake_core.calls


def test_fail_deletes_then_sends(fake_core, tg):
    serve(fake_core, step(7, "final_fail", title="MacBook was not updated to 0.6.0",
                          callbacks=[{"text": "Details", "data": "wo:12"}]))
    run(fake_core, tg)
    assert [n for n, _ in tg.calls] == ["delete_message", "send_message"]
    assert tg.calls[0][1] == {"chat_id": CHAT_ID, "message_id": 55}
    sent = tg.sent()[0]
    assert sent["silent"] is False
    assert sent["reply_markup"] == {"inline_keyboard": [
        [{"text": "Details", "callback_data": "wo:12"}]]}
    assert acked(7, 100) in fake_core.calls


def test_delete_refused_just_sends(fake_core, tg):
    serve(fake_core, step(7, "final_fail"))
    tg.delete_ok = False
    run(fake_core, tg)
    assert [n for n, _ in tg.calls] == ["delete_message", "send_message"]
    assert acked(7, 100) in fake_core.calls


def test_a_silent_failure_stays_silent(fake_core, tg):
    serve(fake_core, step(7, "final_fail", silent=True))
    run(fake_core, tg)
    assert tg.sent()[0]["silent"] is True


def test_the_delivered_row_records_the_message_it_ended_on(fake_core, tg):
    serve(fake_core, step(7, "first", prior=None), step(8, "progress", prior=100),
          step(9, "final_ok", prior=101))
    tg.edit_fail_next(http_error(400, GONE), 1)
    run(fake_core, tg, passes=3)
    assert [c for c in fake_core.calls if c[1].endswith("/delivered")] == [
        acked(7, 100), acked(8, 101), acked(9, 101)]


# --- keyboard ---

def test_url_buttons_and_answer_buttons_render_as_one_inline_keyboard():
    kb = build_keyboard([{"text": "Open in panel", "url": "https://h/sessions/3"}],
                        [{"text": "Allow", "data": "ans:3:1:0", "style": "success"},
                         {"text": "Always", "data": "ans:3:1:1"},
                         {"text": "Deny", "data": "ans:3:1:2", "style": "danger"}],
                        session_id=3)
    assert kb == {"inline_keyboard": [
        [{"text": "Allow", "callback_data": "ans:3:1:0", "style": "success"},
         {"text": "Always", "callback_data": "ans:3:1:1"},
         {"text": "Deny", "callback_data": "ans:3:1:2", "style": "danger"}],
        [{"text": "Show session", "callback_data": "sc:3"},
         {"text": "Open in panel", "url": "https://h/sessions/3"}]]}
    assert build_keyboard([], []) is None


def labels(kb):
    return [[b["text"] for b in r] for r in kb["inline_keyboard"]]


def callbacks_of(*texts):
    return [{"text": t, "data": f"ab:1:{i}"} for i, t in enumerate(texts)]


@pytest.mark.parametrize(("texts", "rows"), [
    (["A", "B", "C", "D"], [["A", "B", "C"], ["D"]]),
    (["1234567890"] * 3, [["1234567890"] * 3]),
    (["12345678901", "B", "C"], [["12345678901", "B"], ["C"]]),
    (["1234567890123456", "B"], [["1234567890123456", "B"]]),
    (["12345678901234567", "B", "C"], [["12345678901234567"], ["B", "C"]]),
    (["Yes", "No"], [["Yes", "No"]]),
    (["Yes", "Yes, don't ask again here", "No"], [["Yes"], ["Yes, don't ask again here"], ["No"]]),
    (["Yes", "Yes, always", "No"], [["Yes", "Yes, always"], ["No"]]),
], ids=["three-short", "three-at-ten", "two-medium", "two-at-sixteen", "long-alone", "yes-no",
        "permission", "permission-medium"])
def test_callback_buttons_are_packed_by_label_length(texts, rows):
    assert labels(build_keyboard([], callbacks_of(*texts))) == rows


def test_url_buttons_never_share_a_row_with_callbacks():
    kb = build_keyboard([{"text": "Open", "url": "https://h/m/1"},
                         {"text": "Logs", "url": "https://h/m/1/logs"}], callbacks_of("Y", "N"))
    assert labels(kb) == [["Y", "N"], ["Open"], ["Logs"]]
    kb = build_keyboard([{"text": "Open", "url": "https://h/s/3"}], callbacks_of("Y", "N"),
                        session_id=3)
    assert labels(kb) == [["Y", "N"], ["Show session", "Open"]]


def test_a_session_row_gets_show_session_beside_open(fake_core, tg):
    serve(fake_core, row(7, session_id=3, buttons=[{"text": "Open", "url": "https://h/sessions/3"}]))
    run(fake_core, tg)
    assert tg.sent()[0]["reply_markup"] == {"inline_keyboard": [
        [{"text": "Show session", "callback_data": "sc:3"},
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
    assert "Show session" not in second["text"]


def test_a_refused_button_url_is_resent_without_buttons(fake_core, tg):
    serve(fake_core, row(7, buttons=[{"text": "Open", "url": "https://localhost/x"}]))
    tg.fail_with = http_error(400, b'{"description":"BUTTON_URL_INVALID"}')
    run(fake_core, tg)
    first, second = tg.sent()
    assert first["reply_markup"] is not None
    assert second["reply_markup"] is None
    assert ("Telegram refused this message's buttons, so their links are listed instead."
            in second["text"])
    assert second["text"].endswith(
        "\nTelegram refused this message's buttons, so their links are listed instead."
        "\nOpen - https://localhost/x")
    assert acked(7, 100) in fake_core.calls


def test_a_400_on_a_row_without_buttons_is_released(fake_core, tg):
    serve(fake_core, row(7))
    tg.fail_with = http_error(400)
    run(fake_core, tg)
    assert len(tg.sent()) == 1
    assert ("POST", "/api/outbox/7/release", {"chat_id": CHAT_ID}) in fake_core.calls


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


def test_the_message_goes_to_its_chat_as_html(fake_core, tg):
    serve(fake_core, row(7))
    run(fake_core, tg)
    sent = tg.sent()[0]
    assert sent["chat_id"] == CHAT_ID
    assert sent["parse_mode"] == "HTML"


# --- text ---

def test_blocks_on_single_line_breaks():
    out = build_message_text("Fix login bug needs your OK", "Claude wants to use Bash.",
                             ["MacBook"])
    assert out == "<b>Fix login bug needs your OK</b>\nClaude wants to use Bash.\n<i>MacBook</i>"


def test_an_empty_meaning_line_is_left_out():
    assert build_message_text("Daily review started", "", ["MacBook"]) == (
        "<b>Daily review started</b>\n<i>MacBook</i>")
    assert build_message_text("Agent restarted on MacBook", None) == (
        "<b>Agent restarted on MacBook</b>")


def test_context_line_is_italic_phrases():
    out = build_message_text("Daily review did not run", "MacBook was offline at 09:00.",
                             ["MacBook", "Mon 09:00"])
    assert out.endswith("\n<i>MacBook · Mon 09:00</i>")
    assert out.count("<i>") == 1


def test_legacy_label_value_facts_read_label_value():
    out = build_message_text("MacBook is not responding", "No heartbeat.",
                             ["Last heartbeat=Sun Nov 22 10:42", "Age=15 min"])
    assert out == ("<b>MacBook is not responding</b>\nNo heartbeat.\n"
                   "<i>Last heartbeat Sun Nov 22 10:42 · Age 15 min</i>")
    out = build_message_text("Daily review did not run", "", [
        "Machine=Mini=Office", "Due=Mon 09:00", "Downtime=3 min"])
    assert out.endswith("<i>Machine Mini=Office · Due Mon 09:00 · Downtime 3 min</i>")


@pytest.mark.parametrize("fact", ["Mini=Office", "a=b", "Office Mac = 2", "machine=x"])
def test_an_equals_sign_inside_a_phrase_stays(fact):
    assert build_message_text("T", "", [fact]).endswith(f"<i>{fact}</i>")


def test_a_quote_is_an_expandable_blockquote_under_the_meaning():
    out = build_message_text("Fix login bug has a question", "", ["MacBook"],
                             quote="Which database?\nPostgres or SQLite")
    assert out == ("<b>Fix login bug has a question</b>\n"
                   "<blockquote expandable>Which database?\nPostgres or SQLite</blockquote>\n"
                   "<i>MacBook</i>")


def test_a_hostile_title_text_quote_and_fact_are_escaped(fake_core, tg):
    serve(fake_core, row(7, title="<b>pwn</b>", text="a & b", quote="</blockquote><x>",
                         facts=["<i>L</i>=<script>x</script>", "Machine=<b>M</b>"]))
    run(fake_core, tg)
    text = tg.sent()[0]["text"]
    assert "<script>" not in text and "<x>" not in text
    assert "&lt;b&gt;pwn&lt;/b&gt;" in text
    assert "a &amp; b" in text
    assert "<blockquote expandable>&lt;/blockquote&gt;&lt;x&gt;</blockquote>" in text
    assert ("<i>&lt;i&gt;L&lt;/i&gt;=&lt;script&gt;x&lt;/script&gt; · "
            "Machine &lt;b&gt;M&lt;/b&gt;</i>") in text


def test_a_row_renders_its_quote_and_facts(fake_core, tg):
    serve(fake_core, row(7, title="Fix login bug is done", text="", quote="All green",
                         facts=["MacBook"]))
    run(fake_core, tg)
    assert tg.sent()[0]["text"] == ("<b>Fix login bug is done</b>\n"
                                    "<blockquote expandable>All green</blockquote>\n"
                                    "<i>MacBook</i>")


# --- failure rules ---

def test_an_ack_failure_leaves_the_row_claimed_rather_than_releasing_it(
        fake_core, tg, monkeypatch):
    # The send already succeeded - the owner has the message. Releasing here
    # instead of logging is the one path that would resend it.
    serve(fake_core, row(7))
    core = Core(fake_core.url, "tok")

    def down(_nid, _chat, _mid):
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

    def down(_nid, _chat):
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


def test_each_delivery_goes_to_its_chat(fake_core, tg):
    serve(fake_core, row(7), row(7, chat_id=OTHER_CHAT),
          step(8, "progress", prior=55), step(8, "progress", prior=66, chat_id=OTHER_CHAT),
          step(9, "final_fail", prior=55), step(9, "final_fail", prior=66, chat_id=OTHER_CHAT))
    run(fake_core, tg, passes=6)
    assert [(name, kw["chat_id"], kw.get("message_id")) for name, kw in tg.calls] == [
        ("send_message", CHAT_ID, None), ("send_message", OTHER_CHAT, None),
        ("edit_message", CHAT_ID, 55), ("edit_message", OTHER_CHAT, 66),
        ("delete_message", CHAT_ID, 55), ("send_message", CHAT_ID, None),
        ("delete_message", OTHER_CHAT, 66), ("send_message", OTHER_CHAT, None),
    ]
    assert [c for c in fake_core.calls if c[1].endswith("/delivered")] == [
        acked(7, 100), acked(7, 101, chat=OTHER_CHAT), acked(8, 55),
        acked(8, 66, chat=OTHER_CHAT), acked(9, 102), acked(9, 103, chat=OTHER_CHAT)]


def test_no_bot_claims_nothing(fake_core, tg):
    serve(fake_core, row(7))
    sleeps = []
    delivery.delivery_loop(Core(fake_core.url, "tok"), BotHolder(), lambda: len(sleeps) >= 1,
                           sleep_fn=sleeps.append, log=lambda _m: None)
    assert sleeps == [delivery.POLL_SECONDS] and fake_core.calls == []


# --- the size guard ---

_TAG = re.compile(r"<(/?)(b|i|blockquote)(?: expandable)?>")


def _balanced(text):
    """Every tag the renderer writes is closed, in order, and nothing else looks like a tag."""
    stack = []
    for match in _TAG.finditer(text):
        if match[1]:
            if not stack or stack.pop() != match[2]:
                return False
        else:
            stack.append(match[2])
    return not stack and _TAG.sub("", text).count("<") == 0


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


def test_quote_with_angle_brackets_and_4000_chars_stays_balanced_and_escaped():
    quote = "<tag> & " * 500
    out = build_message_text("Fix login bug is done", "", ["MacBook"], quote=quote)
    assert len(out) <= delivery.MESSAGE_LIMIT
    assert _balanced(out)
    body = out.split("<blockquote expandable>", 1)[1].split("</blockquote>", 1)[0]
    assert body.startswith("&lt;tag&gt; &amp; ") and body.endswith("(cut)")
    # the cut keeps as much as fits, not what the escaping would have cost
    assert len(out) > delivery.MESSAGE_LIMIT - 20
    assert out.endswith("</blockquote>\n<i>MacBook</i>")


@pytest.mark.parametrize("size", [1, 100, 4000, 4096, 5000, 20000])
def test_4096_still_holds(size):
    big = "<&>" * size
    for title, text, facts, quote in [
            ("t", big, [], None), ("t", "s", [f"Plan={big}"], big),
            ("t", big, [big, big], big), (big, big, [big], big)]:
        out = build_message_text(title, text, facts, quote=quote)
        assert len(out) <= delivery.MESSAGE_LIMIT, size
        assert _balanced(out), size


def test_a_custom_limit_is_honoured():
    out = build_message_text("t", "s", [f"Plan={'p' * 500}"], limit=200)
    assert len(out) <= 200


def test_retry_after_reads_only_a_429_body():
    assert tgapi.retry_after(http_error(429, json.dumps(
        {"parameters": {"retry_after": 3}}).encode())) == 3
    assert tgapi.retry_after(http_error(500, b'{"parameters":{"retry_after":3}}')) is None
    assert tgapi.retry_after(ValueError("x")) is None


@pytest.mark.parametrize("body", [b"", b"[]", b'{"parameters":{"retry_after":"x"}}'])
def test_retry_after_ignores_a_malformed_body(body):
    assert tgapi.retry_after(http_error(429, body)) is None


# --- topics ---

SID = 5
THREAD_GONE = b'{"ok":false,"description":"Bad Request: message thread not found"}'
TOPICS_OFF = b'{"ok":false,"description":"Bad Request: TOPICS_DISABLED"}'
YES = [{"text": "Yes", "data": "ab:1:y"}]


def topic_row(nid=7, topic_id=None, name="Fix login", **fields):
    return row(nid, session_id=SID, topic={"message_thread_id": topic_id, "name": name},
               **fields)


def topic_routes(fake_core, *rows):
    served = Topics()
    serve(fake_core, *rows, fallback=served.route)
    return served


def topic_paths(fake_core):
    return [p for _, p in paths(fake_core) if p.startswith("/api/telegram/topics")]


def outcome(fake_core):
    """The outbox answers the loop gave, in order."""
    return [p.rsplit("/", 1)[-1] for _, p in paths(fake_core)
            if p.endswith(("/delivered", "/release", "/refused"))]


@pytest.mark.parametrize("err", [CoreDown("down"), CoreRefused(500), CoreRefused(502)])
def test_core_down_or_a_5xx_is_about_the_moment(err):
    assert delivery._verdict(err) == "release"


@pytest.mark.parametrize("err", [CoreRefused(400), CoreRefused(404), CoreRefused(409)])
def test_a_core_4xx_is_counted(err):
    assert delivery._verdict(err) == "count"


def test_topics_off_sends_a_session_notice_to_the_main_chat_as_today(fake_core, tg):
    served = topic_routes(fake_core, topic_row(7, callbacks=YES))
    served.archived = {SID}
    run(fake_core, tg, passes=2)
    assert [("message_thread_id" in kw) for kw in tg.sent()] == [False]
    assert topic_paths(fake_core) == []
    assert calls(tg, "create_forum_topic", "delete_forum_topic") == []
    assert acked(7, 100) in fake_core.calls


def test_a_row_without_a_topic_goes_to_the_main_chat(fake_core, tg):
    topic_routes(fake_core, row(7, session_id=SID, topic=None), row(8))
    run(fake_core, tg, passes=2, topics=True)
    assert [("message_thread_id" in kw) for kw in tg.sent()] == [False, False]
    assert not any(p.startswith("/api/telegram/topics/") and "/sessions/" in p
                   for p in topic_paths(fake_core))
    assert calls(tg, "create_forum_topic") == []


def test_a_first_session_notice_makes_its_topic_and_lands_there(fake_core, tg):
    served = topic_routes(fake_core, topic_row(7))
    run(fake_core, tg, topics=True)
    assert calls(tg, "create_forum_topic") == [
        ("create_forum_topic", {"chat_id": CHAT_ID, "name": "Fix login"})]
    assert served.binds == [(CHAT_ID, SID, 9000)]
    assert [kw.get("message_thread_id") for kw in tg.sent()] == [9000]
    assert acked(7, 100) in fake_core.calls


def test_a_bound_topic_is_used_without_telegram_topic_calls(fake_core, tg):
    served = topic_routes(fake_core, topic_row(7, topic_id=77))
    served.bound[(CHAT_ID, SID)] = 77
    run(fake_core, tg, topics=True)
    assert [kw.get("message_thread_id") for kw in tg.sent()] == [77]
    assert calls(tg, "create_forum_topic", "delete_forum_topic") == []
    assert topic_paths(fake_core) == []
    assert acked(7, 100) in fake_core.calls


def test_a_deleted_topic_is_made_again_and_the_notice_lands_once(fake_core, tg):
    served = topic_routes(fake_core, topic_row(7, topic_id=77, callbacks=YES))
    served.bound[(CHAT_ID, SID)] = 77
    tg.fail_next(http_error(400, THREAD_GONE), 1)
    run(fake_core, tg, topics=True)
    first, second = tg.sent()
    assert (first["message_thread_id"], second["message_thread_id"]) == (77, 9000)
    assert second["reply_markup"] == first["reply_markup"] is not None
    assert served.drops == [(CHAT_ID, SID, 77)]
    assert served.bound[(CHAT_ID, SID)] == 9000
    assert outcome(fake_core) == ["delivered"]
    assert acked(7, 100) in fake_core.calls


def test_a_deleted_topic_that_cannot_be_made_again_lands_in_the_main_chat(fake_core, tg):
    served = topic_routes(fake_core, topic_row(7, topic_id=77))
    served.bound[(CHAT_ID, SID)] = 77
    tg.fail_next(http_error(400, THREAD_GONE), 1)
    tg.fail_topic_next(http_error(400, TOPICS_OFF), 1)
    run(fake_core, tg, topics=True)
    assert [kw.get("message_thread_id") for kw in tg.sent()] == [77, None]
    assert served.bound[(CHAT_ID, SID)] == 77
    assert outcome(fake_core) == ["delivered"]


def test_topic_mode_switched_off_sends_to_the_main_chat(fake_core, tg):
    topic_routes(fake_core, topic_row(7))
    tg.fail_topic_next(http_error(400, TOPICS_OFF), 1)
    run(fake_core, tg, topics=True)
    assert len(calls(tg, "create_forum_topic")) == 1
    assert [("message_thread_id" in kw) for kw in tg.sent()] == [False]
    assert outcome(fake_core) == ["delivered"]


def test_a_create_refused_with_403_tries_the_main_chat(fake_core, tg):
    topic_routes(fake_core, topic_row(7))
    tg.fail_topic_next(http_error(403), 1)
    run(fake_core, tg, topics=True)
    assert len(calls(tg, "create_forum_topic")) == 1
    assert [("message_thread_id" in kw) for kw in tg.sent()] == [False]
    assert outcome(fake_core) == ["delivered"]


def test_a_create_and_a_main_send_refused_with_403_refuse_the_delivery(fake_core, tg):
    topic_routes(fake_core, topic_row(7))
    tg.fail_topic_next(http_error(403), 1)
    tg.fail_next(http_error(403), 1)
    run(fake_core, tg, topics=True)
    assert len(calls(tg, "create_forum_topic")) == 1
    assert [("message_thread_id" in kw) for kw in tg.sent()] == [False]
    assert outcome(fake_core) == ["refused"]


def test_an_unknown_400_in_a_bound_topic_lands_in_the_main_chat(fake_core, tg):
    served = topic_routes(fake_core, topic_row(7, topic_id=77))
    served.bound[(CHAT_ID, SID)] = 77
    # a session row always has Details, so the keyboard fallback is tried in the topic first
    tg.fail_next(http_error(400, TOPICS_OFF), 2)
    run(fake_core, tg, topics=True)
    sends = tg.sent()
    assert [kw.get("message_thread_id") for kw in sends] == [77, 77, None]
    assert sends[2]["reply_markup"] == sends[0]["reply_markup"] is not None
    assert outcome(fake_core) == ["delivered"]
    assert served.drops == []
    assert served.bound[(CHAT_ID, SID)] == 77


def test_a_refused_button_row_in_a_topic_is_resent_into_that_topic(fake_core, tg):
    served = topic_routes(fake_core, topic_row(
        7, topic_id=77, buttons=[{"text": "Open", "url": "https://localhost/x"}]))
    served.bound[(CHAT_ID, SID)] = 77
    tg.fail_next(http_error(400, b'{"description":"BUTTON_URL_INVALID"}'), 1)
    run(fake_core, tg, topics=True)
    first, second = tg.sent()
    assert (first["message_thread_id"], second["message_thread_id"]) == (77, 77)
    assert first["reply_markup"] is not None
    assert second["reply_markup"] is None
    assert outcome(fake_core) == ["delivered"]


def test_core_down_while_binding_releases_the_row(fake_core, tg, monkeypatch):
    topic_routes(fake_core, *[topic_row(7)] * delivery.SEND_ATTEMPTS)
    core = Core(fake_core.url, "tok")

    def bind(chat_id, session_id, topic_id):
        raise CoreDown("down")

    monkeypatch.setattr(core, "bind_topic", bind)
    run(fake_core, tg, passes=delivery.SEND_ATTEMPTS, core=core, topics=True)
    assert outcome(fake_core) == ["release"] * delivery.SEND_ATTEMPTS
    assert tg.sent() == []
    assert len(calls(tg, "delete_forum_topic")) == delivery.SEND_ATTEMPTS


def test_a_5xx_while_binding_releases_the_row(fake_core, tg):
    served = topic_routes(fake_core, *[topic_row(7)] * delivery.SEND_ATTEMPTS)
    served.bind_answer = (500, {"detail": "db down"})
    run(fake_core, tg, passes=delivery.SEND_ATTEMPTS, topics=True)
    assert outcome(fake_core) == ["release"] * delivery.SEND_ATTEMPTS
    assert tg.sent() == []


def test_a_bind_refusal_falls_back_to_the_main_chat(fake_core, tg):
    served = topic_routes(fake_core, topic_row(7))
    served.bind_answer = (409, {"detail": "That topic belongs to another session"})
    run(fake_core, tg, topics=True)
    assert [("message_thread_id" in kw) for kw in tg.sent()] == [False]
    assert outcome(fake_core) == ["delivered"]
    assert calls(tg, "delete_forum_topic") == [
        ("delete_forum_topic", {"chat_id": CHAT_ID, "topic_id": 9000})]


def test_an_unlinked_chat_on_bind_falls_back_to_the_main_chat(fake_core, tg):
    served = topic_routes(fake_core, topic_row(7))
    served.bind_answer = (404, {"detail": "chat not linked"})
    run(fake_core, tg, topics=True)
    assert [("message_thread_id" in kw) for kw in tg.sent()] == [False]
    assert outcome(fake_core) == ["delivered"]
    assert calls(tg, "delete_forum_topic") == [
        ("delete_forum_topic", {"chat_id": CHAT_ID, "topic_id": 9000})]


CHAT_NOT_FOUND = b'{"ok":false,"description":"Bad Request: chat not found"}'
RETRY_17 = b'{"ok":false,"parameters":{"retry_after":17}}'


def test_a_garbled_create_answer_lands_in_the_main_chat(fake_core, tg):
    served = topic_routes(fake_core, topic_row(7))
    tg.fail_topic_next(ValueError("createForumTopic answered no topic id"), 1)
    run(fake_core, tg, topics=True)
    assert len(calls(tg, "create_forum_topic")) == 1
    assert [("message_thread_id" in kw) for kw in tg.sent()] == [False]
    assert served.binds == []
    assert outcome(fake_core) == ["delivered"]


@pytest.mark.parametrize("err", [http_error(500), http_error(401)], ids=["500", "401"])
def test_a_transient_or_bot_wide_create_failure_releases_the_row(fake_core, tg, err):
    served = topic_routes(fake_core, topic_row(7))
    tg.fail_topic_next(err, 1)
    sleeps = run(fake_core, tg, topics=True)
    assert tg.sent() == []
    assert served.binds == []
    assert outcome(fake_core) == ["release"]
    assert sleeps == [delivery.POLL_SECONDS]


def test_a_rate_limited_create_lands_in_the_main_chat_without_waiting(fake_core, tg):
    served = topic_routes(fake_core, topic_row(7))
    # with a retry_after the bot's pacer would hold the main-chat send too (test_pacer)
    tg.fail_topic_next(http_error(429), 1)
    sleeps = run(fake_core, tg, topics=True)
    assert len(calls(tg, "create_forum_topic")) == 1
    assert [("message_thread_id" in kw) for kw in tg.sent()] == [False]
    assert served.binds == []
    assert outcome(fake_core) == ["delivered"]
    assert sleeps == [delivery.SEND_GAP_SECONDS]


@pytest.mark.parametrize("err", [http_error(403), http_error(400, CHAT_NOT_FOUND)],
                         ids=["403", "chat not found"])
def test_a_chat_refusal_in_a_topic_lets_the_main_chat_send_decide(fake_core, tg, err):
    served = topic_routes(fake_core, topic_row(7, topic_id=77))
    served.bound[(CHAT_ID, SID)] = 77
    tg.fail_next(err, 1)
    run(fake_core, tg, topics=True)
    assert [kw.get("message_thread_id") for kw in tg.sent()] == [77, None]
    assert outcome(fake_core) == ["delivered"]
    assert served.bound[(CHAT_ID, SID)] == 77


@pytest.mark.parametrize("err", [http_error(403), http_error(400, CHAT_NOT_FOUND)],
                         ids=["403", "chat not found"])
def test_a_chat_refusal_in_a_topic_and_the_main_chat_refuses_the_delivery(fake_core, tg, err):
    served = topic_routes(fake_core, topic_row(7, topic_id=77))
    served.bound[(CHAT_ID, SID)] = 77
    tg.fail_next(err, 2)
    run(fake_core, tg, topics=True)
    assert [kw.get("message_thread_id") for kw in tg.sent()] == [77, None]
    assert outcome(fake_core) == ["refused"]


def test_a_topic_bound_meanwhile_is_used_and_the_new_one_deleted(fake_core, tg):
    served = topic_routes(fake_core, topic_row(7, topic_id=None))
    served.bound[(CHAT_ID, SID)] = 55  # the card's button bound one after core's claim
    run(fake_core, tg, topics=True)
    assert [kw.get("message_thread_id") for kw in tg.sent()] == [55]
    assert calls(tg, "delete_forum_topic") == [
        ("delete_forum_topic", {"chat_id": CHAT_ID, "topic_id": 9000})]
    assert served.bound[(CHAT_ID, SID)] == 55
    assert outcome(fake_core) == ["delivered"]


def test_a_gone_topic_already_rebound_elsewhere_uses_the_new_binding(fake_core, tg):
    served = topic_routes(fake_core, topic_row(7, topic_id=77, callbacks=YES))
    served.bound[(CHAT_ID, SID)] = 66  # the card's button already made it again
    tg.fail_next(http_error(400, THREAD_GONE), 1)
    run(fake_core, tg, topics=True)
    assert served.drops == [(CHAT_ID, SID, 77)]
    assert served.bound[(CHAT_ID, SID)] == 66
    assert calls(tg, "delete_forum_topic") == [
        ("delete_forum_topic", {"chat_id": CHAT_ID, "topic_id": 9000})]
    first, second = tg.sent()
    assert (first["message_thread_id"], second["message_thread_id"]) == (77, 66)
    assert second["reply_markup"] == first["reply_markup"] is not None
    assert outcome(fake_core) == ["delivered"]


# --- the archive sweep ---

def archived(fake_core, bound):
    served = topic_routes(fake_core)
    served.archived = {SID}
    served.bound.update(bound)
    return served


def test_the_idle_loop_sweeps_archived_topics(fake_core, tg):
    served = archived(fake_core, {(1001, SID): 77})
    sleeps = run(fake_core, tg, topics=True)
    assert calls(tg, "delete_forum_topic") == [
        ("delete_forum_topic", {"chat_id": 1001, "topic_id": 77})]
    assert served.drops == [(1001, SID, 77)]
    assert served.bound == {}
    assert ("GET", f"/api/telegram/topics/archived?limit={delivery.SWEEP_BATCH}") \
        in paths(fake_core)
    assert sleeps == [delivery.SEND_GAP_SECONDS, delivery.POLL_SECONDS]


def test_the_sweep_drops_a_topic_already_gone(fake_core, tg):
    served = archived(fake_core, {(1001, SID): 77})
    tg.delete_topic_ok = False
    run(fake_core, tg, topics=True)
    assert served.bound == {}


def test_the_sweep_drops_the_topic_of_a_chat_telegram_refuses(fake_core, tg):
    served = archived(fake_core, {(1001, SID): 77})
    tg.fail_topic_next(http_error(403), 1)
    run(fake_core, tg, topics=True)
    assert served.bound == {}


@pytest.mark.parametrize("err", [OSError("down"), http_error(500), http_error(429, RETRY_17)],
                         ids=["transport", "500", "429"])
def test_the_sweep_keeps_the_binding_on_a_transport_error(fake_core, tg, err):
    served = archived(fake_core, {(1001, SID): 77, (1002, SID): 78})
    tg.fail_topic_next(err, 1)
    log = []
    sleeps = run(fake_core, tg, log=log, topics=True)
    assert served.drops == []
    assert served.bound == {(1001, SID): 77, (1002, SID): 78}
    assert len(calls(tg, "delete_forum_topic")) == 1  # the sweep ends at the first failure
    assert log == [f"topic sweep failed for session {SID}: {type(err).__name__}"]
    assert sleeps == [delivery.POLL_SECONDS]  # the claims never wait for the sweep


def test_a_rate_limited_sweep_holds_back_only_the_sweep(fake_core, tg):
    served = archived(fake_core, {(1001, SID): 77})
    tg.fail_topic_next(http_error(429, RETRY_17), 1)
    sleeps = run(fake_core, tg, passes=5, topics=True)
    claims = [p for p in paths(fake_core) if p == ("POST", "/api/outbox/claim")]
    assert len(claims) == 5  # one claim every POLL_SECONDS all along
    deletes = calls(tg, "delete_forum_topic")
    assert len(deletes) == 2  # at 0 s (429), then not before 17 s: at 20 s
    assert served.bound == {}
    assert sleeps == [delivery.POLL_SECONDS] * 4 + [delivery.SEND_GAP_SECONDS,
                                                    delivery.POLL_SECONDS]


def test_the_sweep_stops_when_core_cannot_answer(fake_core, tg):
    served = archived(fake_core, {(1001, SID): 77})
    fake_core.router = None
    fake_core.reply("GET", "/api/telegram/topics/archived", 503, {"detail": "down"})
    log = []
    run(fake_core, tg, log=log, topics=True)
    assert calls(tg, "delete_forum_topic") == []
    assert served.bound == {(1001, SID): 77}
    assert log == ["topic sweep failed: CoreRefused"]


def test_no_sweep_while_topics_are_off(fake_core, tg):
    archived(fake_core, {(1001, SID): 77})
    run(fake_core, tg)
    assert topic_paths(fake_core) == []
    assert calls(tg, "delete_forum_topic") == []


# --- rich notices ---

CANT_PARSE = b'{"ok":false,"description":"Bad Request: can\'t parse entities: bad tag"}'
NO_RICH = b'{"ok":false,"description":"Not Found: method not found"}'


def rich_bot(tg):
    tg.rich_messages = True
    return tg


def names(tg):
    return [name for name, _ in tg.calls]


def test_the_rich_form_is_a_bold_title_paragraphs_details_and_an_italic_line():
    out = build_message_text("Fix <login> is done", "line one\n\nline & two", ["MacBook"],
                             quote="did a < b", shape=delivery._render_rich)
    assert out == ("<p><b>Fix &lt;login&gt; is done</b></p><p>line one</p><p>line &amp; two</p>"
                   "<details><summary>Details</summary><blockquote>did a &lt; b</blockquote>"
                   "</details><p><i>MacBook</i></p>")
    assert build_message_text("T", "", [], shape=delivery._render_rich) == "<p><b>T</b></p>"


def test_the_rich_form_fits_its_own_limit():
    whole = build_message_text("t", "x" * 10000, ["MacBook"], quote="q" * 600,
                               limit=delivery.RICH_LIMIT, shape=delivery._render_rich)
    assert "x" * 10000 in whole and "q" * 600 in whole and "(cut)" not in whole
    out = build_message_text("t", "x" * 40000, ["MacBook"], quote="q" * 600,
                             limit=delivery.RICH_LIMIT, shape=delivery._render_rich)
    assert len(out) <= delivery.RICH_LIMIT
    assert out.endswith("<p><i>MacBook</i></p>")


def test_the_text_form_is_the_same_blocks_unescaped():
    out = build_message_text("a < b", "x & y", ["MacBook"], quote="<q>",
                             shape=delivery._render_text)
    assert out == "a < b\nx & y\n<q>\nMacBook"


def test_a_notice_goes_rich_while_the_bot_has_rich_messages(fake_core, tg):
    serve(fake_core, row(7, title="Done", text="ok", quote="summary", silent=True,
                         callbacks=YES))
    run(fake_core, rich_bot(tg))
    assert names(tg) == ["send_rich_message"]
    sent = tg.calls[0][1]
    assert sent["html"] == ("<p><b>Done</b></p><p>ok</p><details><summary>Details</summary>"
                            "<blockquote>summary</blockquote></details>")
    assert sent["silent"] is True
    assert sent["reply_markup"] == {"inline_keyboard": [
        [{"text": "Yes", "callback_data": "ab:1:y"}]]}
    assert acked(7, 100) in fake_core.calls


def test_a_refused_rich_form_goes_as_plain_html(fake_core, tg):
    serve(fake_core, row(7, title="Done", text="secret words"))
    rich_bot(tg).rich_fail_next(http_error(400, b'{"description":"Bad Request: bad rich"}'), 1)
    log = []
    run(fake_core, tg, log=log)
    assert names(tg) == ["send_rich_message", "send_message"]
    assert tg.sent()[0]["text"] == "<b>Done</b>\nsecret words"
    assert tg.sent()[0]["parse_mode"] == "HTML"
    assert acked(7, 100) in fake_core.calls
    assert tg.rich_messages is True  # one refusal is about this message, not the bot
    assert any("#7: rich form refused (HTTPError 400)" in line for line in log)
    assert not any("secret" in line for line in log)


def test_a_bot_without_rich_messages_turns_rich_off(fake_core, tg):
    serve(fake_core, row(7), row(8))
    rich_bot(tg).rich_fail_next(http_error(404, NO_RICH), 1)
    run(fake_core, tg, passes=2)
    assert names(tg) == ["send_rich_message", "send_message", "send_message"]
    assert tg.rich_messages is False
    assert [c for c in fake_core.calls if c[1].endswith("/delivered")] == [
        acked(7, 100), acked(8, 101)]


@pytest.mark.parametrize("err", [http_error(429, b'{"parameters":{"retry_after":3}}'),
                                 urllib.error.URLError("down"), http_error(502),
                                 http_error(401)],
                         ids=["429", "transport", "5xx", "401"])
def test_a_rich_failure_that_is_no_refusal_is_not_retried_plain(fake_core, tg, err):
    serve(fake_core, row(7))
    rich_bot(tg).rich_fail_next(err, 1)
    run(fake_core, tg)
    assert names(tg) == ["send_rich_message"]
    assert ("POST", "/api/outbox/7/release", {"chat_id": CHAT_ID}) in fake_core.calls


def test_a_chat_refused_on_the_rich_send_refuses_at_once(fake_core, tg):
    serve(fake_core, row(7))
    rich_bot(tg).rich_fail_next(http_error(403, BLOCKED), 1)
    run(fake_core, tg)
    assert names(tg) == ["send_rich_message"]
    assert outcome(fake_core) == ["refused"]


def test_html_telegram_cannot_parse_goes_as_plain_text(fake_core, tg):
    serve(fake_core, row(7, title="a < b", text="x", quote="q", facts=["MacBook"]))
    rich_bot(tg).rich_fail_next(http_error(400), 1)
    tg.fail_next(http_error(400, CANT_PARSE), 1)
    run(fake_core, tg)
    assert names(tg) == ["send_rich_message", "send_message", "send_message"]
    plain = tg.sent()[1]
    assert plain["parse_mode"] is None
    assert plain["text"] == "a < b\nx\nq\nMacBook"
    assert acked(7, 100) in fake_core.calls


def test_another_400_on_the_html_is_not_sent_as_plain_text(fake_core, tg):
    serve(fake_core, row(7))
    tg.fail_next(http_error(400), 1)
    run(fake_core, tg)
    assert names(tg) == ["send_message"]
    assert ("POST", "/api/outbox/7/release", {"chat_id": CHAT_ID}) in fake_core.calls


def test_a_refused_button_row_goes_rich_again_without_its_buttons(fake_core, tg):
    serve(fake_core, row(7, buttons=[{"text": "Open", "url": "https://localhost/x"}]))
    refused = http_error(400, b'{"description":"BUTTON_URL_INVALID"}')
    rich_bot(tg).rich_fail_next(refused, 1)
    tg.fail_next(http_error(400, b'{"description":"BUTTON_URL_INVALID"}'), 1)
    run(fake_core, tg)
    assert names(tg) == ["send_rich_message", "send_message", "send_rich_message"]
    last = tg.calls[-1][1]
    assert last["reply_markup"] is None
    assert "<p>Open - https://localhost/x</p>" in last["html"]
    assert acked(7, 100) in fake_core.calls


def test_a_gone_topic_on_the_rich_send_is_made_again_without_a_plain_try(fake_core, tg):
    served = topic_routes(fake_core, topic_row(7, topic_id=77))
    served.bound[(CHAT_ID, SID)] = 77
    rich_bot(tg).rich_fail_next(http_error(400, THREAD_GONE), 1)
    run(fake_core, tg, topics=True)
    sends = calls(tg, "send_rich_message", "send_message")
    assert [(n, kw.get("message_thread_id")) for n, kw in sends] == [
        ("send_rich_message", 77), ("send_rich_message", 9000)]
    assert outcome(fake_core) == ["delivered"]


@pytest.mark.parametrize("name", ["progress", "final_ok"])
def test_a_thread_edit_goes_rich_first(fake_core, tg, name):
    serve(fake_core, step(7, name, title="Updated"))
    run(fake_core, rich_bot(tg))
    assert tg.calls == [("edit_rich_message", {
        "chat_id": CHAT_ID, "message_id": 55, "html": "<p><b>Updated</b></p><p>x</p>",
        "reply_markup": None})]
    assert acked(7, 55) in fake_core.calls


def test_a_refused_rich_edit_edits_plain(fake_core, tg):
    serve(fake_core, step(7, "progress", title="Updated"))
    rich_bot(tg).rich_edit_fail_next(http_error(400, b'{"description":"Bad Request: plain"}'), 1)
    run(fake_core, tg)
    assert names(tg) == ["edit_rich_message", "edit_message"]
    assert tg.calls[1][1]["text"] == "<b>Updated</b>\nx"
    assert acked(7, 55) in fake_core.calls


def test_a_gone_message_on_the_rich_edit_is_sent_silently_in_its_place(fake_core, tg):
    serve(fake_core, step(7, "final_ok"))
    rich_bot(tg).rich_edit_fail_next(http_error(400, GONE), 1)
    run(fake_core, tg)
    assert names(tg) == ["edit_rich_message", "send_rich_message"]
    assert tg.calls[1][1]["silent"] is True
    assert acked(7, 100) in fake_core.calls


# --- a report's document ---

FULL = "# Summary\n" + "line of the report\n" * 60


def report_row(nid=7, **fields):
    return row(nid, kind="report", session_id=SID, title="✅ Done · Fix login",
               quote=FULL[:600] + "...", document=FULL, **fields)


def test_a_report_with_a_document_sends_it_after_the_notice(fake_core, tg):
    serve(fake_core, report_row(7, topic={"message_thread_id": None, "name": "Fix login"}))
    run(fake_core, tg)
    assert names(tg) == ["send_message", "send_document"]
    assert tg.calls[1][1] == {"chat_id": CHAT_ID, "name": f"report-{SID}.md", "content": FULL,
                              "mime": "text/markdown", "caption": "Fix login",
                              "message_thread_id": None, "silent": True}
    assert acked(7, 100) in fake_core.calls  # the notice's id, never the document's


def test_a_report_document_lands_in_the_notices_topic(fake_core, tg):
    served = topic_routes(fake_core, report_row(7, topic={"message_thread_id": 77,
                                                          "name": "Fix login"}))
    served.bound[(CHAT_ID, SID)] = 77
    run(fake_core, rich_bot(tg), topics=True)
    assert names(tg) == ["send_rich_message", "send_document"]
    assert tg.calls[1][1]["message_thread_id"] == 77
    assert acked(7, 100) in fake_core.calls


def test_a_report_document_follows_a_notice_sent_to_the_main_chat(fake_core, tg):
    served = topic_routes(fake_core, report_row(7, topic={"message_thread_id": 77,
                                                          "name": "Fix login"}))
    served.bound[(CHAT_ID, SID)] = 77
    tg.fail_next(http_error(403, BLOCKED), 1)  # refused in the topic: the main chat decides
    run(fake_core, tg, topics=True)
    assert [kw.get("message_thread_id") for kw in tg.sent()] == [77, None]
    assert calls(tg, "send_document")[0][1]["message_thread_id"] is None


def test_a_report_document_without_a_topic_name_is_captioned_by_the_session(fake_core, tg):
    serve(fake_core, report_row(7, topic=None))
    run(fake_core, tg)
    assert calls(tg, "send_document")[0][1]["caption"] == f"Session {SID}"


@pytest.mark.parametrize("err", [http_error(400, b'{"description":"Bad Request: no"}'),
                                 http_error(429, b'{"parameters":{"retry_after":3}}'),
                                 urllib.error.URLError("down"), ValueError("garbled")],
                         ids=["400", "429", "transport", "garbled"])
def test_a_failed_document_is_logged_and_the_notice_still_acked(fake_core, tg, err):
    serve(fake_core, report_row(7))
    tg.document_fail_next(err, 1)
    log = []
    sleeps = run(fake_core, tg, log=log)
    assert names(tg) == ["send_message", "send_document"]
    assert outcome(fake_core) == ["delivered"]
    assert acked(7, 100) in fake_core.calls
    assert sleeps == [delivery.SEND_GAP_SECONDS]
    failed = [line for line in log if "report document failed" in line]
    code = f" {err.code}" if hasattr(err, "code") else ""
    assert failed == [
        f"outbox row #7: report document failed for session {SID}: {type(err).__name__}{code}"]
    assert not any("line of the report" in line or "Fix login" in line for line in log)


def test_a_row_without_a_document_sends_none(fake_core, tg):
    serve(fake_core, row(7, kind="report", session_id=SID, document=None), row(8))
    run(fake_core, tg, passes=2)
    assert calls(tg, "send_document") == []


def test_a_notice_that_fails_sends_no_document(fake_core, tg):
    serve(fake_core, report_row(7))
    tg.fail_with = urllib.error.URLError("down")
    run(fake_core, tg)
    assert calls(tg, "send_document") == []
    assert outcome(fake_core) == ["release"]


def test_a_notice_with_answer_buttons_stays_plain(fake_core, tg):
    serve(fake_core, row(7, kind="needs_input", session_id=SID, callbacks=YES),
          row(8, kind="needs_input", session_id=SID))
    run(fake_core, rich_bot(tg), passes=2)
    assert names(tg) == ["send_message", "send_rich_message"]


# --- the paused notice's accounts and the plan approval's labels ---------------------------------


def paused_row(session_id=42, **fields):
    return row(11, kind="paused", session_id=session_id, title="Paused at the usage limit",
               text="It can go on after the limit resets, or on another account.", **fields)


def with_sessions(fake_core, machines, sessions, *rows):
    """The claim answers `rows`; every other path is the fixture world of `worlds`."""
    worlds.serve(fake_core, machines, sessions,
                 details={s["id"]: worlds.detail(s) for s in sessions})
    serve(fake_core, *rows, fallback=fake_core.router)


def keyboard_of(tg):
    return tg.sent()[0]["reply_markup"]["inline_keyboard"]


def test_paused_notice_offers_other_accounts(fake_core, tg):
    machine = worlds.machine(1, "Mac Studio", active=2, accounts=(1, 2, 3))
    machine["accounts"][2]["label"] = "work"
    with_sessions(fake_core, [machine], [worlds.session(42, 1, state="idle")], paused_row())
    run(fake_core, tg)
    assert keyboard_of(tg) == [
        [{"text": "Continue as #1 user1", "callback_data": "pa:42:1"}],
        [{"text": "Continue as #3 work", "callback_data": "pa:42:3"}],
        [{"text": "Show session", "callback_data": "sc:42"}]]
    assert acked(11, 100) in fake_core.calls


def test_a_pinned_sessions_paused_notice_leaves_out_its_own_account(fake_core, tg):
    machine = worlds.machine(1, "Mac Studio", active=2, accounts=(1, 2, 3))
    with_sessions(fake_core, [machine], [worlds.session(42, 1, state="idle", account=1)],
                  paused_row())
    run(fake_core, tg)
    assert [b["callback_data"] for r in keyboard_of(tg) for b in r] == [
        "pa:42:2", "pa:42:3", "sc:42"]


def test_a_paused_notice_goes_plain_with_its_buttons(fake_core, tg):
    machine = worlds.machine(1, "Mac Studio", active=2, accounts=(1, 2))
    with_sessions(fake_core, [machine], [worlds.session(42, 1, state="idle")], paused_row())
    tg.rich_messages = True  # a rich bot still sends this one plain: the press edits its text
    run(fake_core, tg, passes=1)
    assert [name for name, _ in tg.calls if name in ("send_message", "send_rich_message")] == [
        "send_message"]


@pytest.mark.parametrize("accounts", [(2,), None])
def test_a_machine_with_no_other_account_offers_none(fake_core, tg, accounts):
    machine = worlds.machine(1, "Mac Studio", active=2, accounts=accounts)
    with_sessions(fake_core, [machine], [worlds.session(42, 1, state="idle")], paused_row())
    run(fake_core, tg)
    assert [b["callback_data"] for r in keyboard_of(tg) for b in r] == ["sc:42"]


def test_an_unpinned_session_on_a_mac_with_no_active_account_offers_none(fake_core, tg):
    machine = worlds.machine(1, "Mac Studio", active=None, accounts=(1, 2, 3))
    with_sessions(fake_core, [machine], [worlds.session(42, 1, state="idle")], paused_row())
    run(fake_core, tg)
    assert [b["callback_data"] for r in keyboard_of(tg) for b in r] == ["sc:42"]


def test_a_pinned_session_on_a_mac_with_no_active_account_offers_the_others(fake_core, tg):
    machine = worlds.machine(1, "Mac Studio", active=None, accounts=(1, 2))
    with_sessions(fake_core, [machine], [worlds.session(42, 1, state="idle", account=1)],
                  paused_row())
    run(fake_core, tg)
    assert [b["callback_data"] for r in keyboard_of(tg) for b in r] == ["pa:42:2", "sc:42"]


def test_a_paused_notice_is_delivered_without_buttons_when_core_cannot_say(fake_core, tg):
    serve(fake_core, paused_row(), fallback=lambda m, p, b: (500, {"detail": "boom"}))
    log = []
    run(fake_core, tg, log=log)
    assert [b["callback_data"] for r in keyboard_of(tg) for b in r] == ["sc:42"]
    assert acked(11, 100) in fake_core.calls
    assert any("cs-42" in line and "CoreRefused" in line for line in log)  # ids and type only
    assert not any("boom" in line for line in log)


def plan_marker(tool):
    return {"id": 1, "kind": "permission", "call_key": "c", "agent_id": None,
            "tool_name": tool, "options": ["allow", "allow_always", "deny"], "multi": False,
            "notified": True, "text": None, "request_id": "r1"}


def approval_row(**fields):
    callbacks = [{"text": "Allow", "data": "ans:42:1:allow", "style": "success"},
                 {"text": "Always allow", "data": "ans:42:1:allow_always"},
                 {"text": "Deny", "data": "ans:42:1:deny", "style": "danger"}]
    return row(12, kind="needs_input", session_id=42, callbacks=callbacks, **fields)


def test_a_plan_approval_notice_says_approve_plan_and_keep_planning(fake_core, tg):
    session = worlds.session(42, 1, state="needs_input", markers=[plan_marker("ExitPlanMode")])
    with_sessions(fake_core, [worlds.machine(1, "Mac Studio")], [session], approval_row())
    run(fake_core, tg)
    assert [(b["text"], b["callback_data"], b.get("style"))
            for r in keyboard_of(tg) for b in r][:3] == [
        ("Approve plan", "ans:42:1:allow", "success"),
        ("Always allow", "ans:42:1:allow_always", None),
        ("Keep planning", "ans:42:1:deny", "danger")]


def test_a_stale_plan_notice_keeps_core_s_labels(fake_core, tg):
    """The session now waits on a plan (marker 2); the notice asks about marker 1."""
    marker = {**plan_marker("ExitPlanMode"), "id": 2}
    session = worlds.session(42, 1, state="needs_input", markers=[marker])
    with_sessions(fake_core, [worlds.machine(1, "Mac Studio")], [session], approval_row())
    run(fake_core, tg)
    assert [b["text"] for r in keyboard_of(tg) for b in r][:3] == ["Allow", "Always allow", "Deny"]


def test_another_tools_approval_keeps_core_s_labels(fake_core, tg):
    session = worlds.session(42, 1, state="needs_input", markers=[plan_marker("Bash")])
    with_sessions(fake_core, [worlds.machine(1, "Mac Studio")], [session], approval_row())
    run(fake_core, tg)
    assert [b["text"] for r in keyboard_of(tg) for b in r][:3] == [
        "Allow", "Always allow", "Deny"]


def test_an_approval_notice_keeps_core_s_labels_when_core_cannot_say(fake_core, tg):
    serve(fake_core, approval_row(), fallback=lambda m, p, b: (500, {"detail": "boom"}))
    run(fake_core, tg)
    assert [b["text"] for r in keyboard_of(tg) for b in r][:3] == ["Allow", "Always allow", "Deny"]


def codex_machine():
    """Claude's accounts 1-3 (2 active) and Codex's 1 (work, active), 2 (spare), 3 (signed out)."""
    machine = worlds.machine(1, "Mac Studio", active=2, accounts=(1, 2, 3))
    machine["agents"] = [*machine["agents"], worlds.codex_agent()]
    machine["accounts"] += [worlds.account(1, active=True, alias="work", agent="codex"),
                            worlds.account(2, alias="spare", agent="codex"),
                            worlds.account(3, alias="old", agent="codex", signed_in=False)]
    return machine


def test_paused_notice_offers_the_agents_accounts(fake_core, tg):
    session = worlds.session(42, 1, state="idle", agent="codex")
    with_sessions(fake_core, [codex_machine()], [session], paused_row())
    run(fake_core, tg)
    # Codex's other signed-in account, not Claude's #1 and #3
    assert keyboard_of(tg) == [
        [{"text": "Continue as #2 spare", "callback_data": "pa:42:2"}],
        [{"text": "Show session", "callback_data": "sc:42"}]]


def test_a_pinned_codex_sessions_paused_notice_leaves_out_its_own_account(fake_core, tg):
    session = worlds.session(42, 1, state="idle", agent="codex", account=2)
    with_sessions(fake_core, [codex_machine()], [session], paused_row())
    run(fake_core, tg)
    assert [b["callback_data"] for r in keyboard_of(tg) for b in r] == ["pa:42:1", "sc:42"]
