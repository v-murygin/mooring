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

from wm_telegram import delivery, tgapi
from wm_telegram.core import Core, CoreDown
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


def holding(tg):
    """A holder whose bot is the `tg` recorder."""
    held = BotHolder(make_client=lambda _token: tg)
    held.swap("7000001:" + "A" * 35, 7000001, 1)
    return held


def run(fake_core, tg, passes=1, log=None, core=None):
    """Run the loop for `passes` sleeps; returns the recorded sleeps."""
    sleeps = []
    delivery.delivery_loop(
        core or Core(fake_core.url, "tok"), holding(tg),
        lambda: len(sleeps) >= passes,
        sleep_fn=sleeps.append,
        log=(log.append if log is not None else lambda _m: None),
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
