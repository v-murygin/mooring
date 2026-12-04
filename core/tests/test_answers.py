"""Answer buttons: the offer, the compare-and-set consume, reopen and the Telegram lookups."""

import json
import threading

import psycopg
import pytest
from conftest import TEST_DSN
from helpers import PANEL_TOKEN, TELEGRAM_TOKEN, call
from psycopg.rows import dict_row
from test_sessions import (  # noqa: F401 - fresh_absences is an autouse fixture
    add_session,
    events_of,
    fresh_absences,
    item,
    machine,
    notifications,
    post_events,
    session_row,
)

from wm_core import answers, db, dialog_keys, http, sessions
from wm_core.states import Marker

NOW = http.utcnow()
FRUIT = {"question": "Which fruit?", "options": ["Apple", "Banana", "Cherry"],
         "multi_select": False}
PETS = {"question": "Which pets?", "options": ["Cat", "Dog", "Fish"], "multi_select": True}
NOT_OPEN = {"detail": "This question is no longer open"}


@pytest.fixture
def conn_factory(conn):
    opened = []

    def open_one():
        c = psycopg.connect(TEST_DSN, row_factory=dict_row)
        opened.append(c)
        return c

    yield open_one
    for c in opened:
        c.close()


def new_session(conn, name: str = "studio", origin: str = "platform") -> tuple[int, str]:
    mid, token = machine(conn, name)
    return add_session(conn, mid, origin=origin), token


def ingest(conn, token: str, sid: int, type_: str, *, generation: int = 0, **fields) -> None:
    status, out = post_events(conn, token, item(sid, type_, generation=generation, **fields))
    assert (status, out["accepted"]) == (200, 1), out


def needs_permission(conn, tool: str = "Bash", *, session=None, key: str = "k1",
                     agent: str | None = None) -> tuple[int, int, int]:
    """A session with a permission marker made from an ingested `PermissionRequest`."""
    sid, token = session or new_session(conn)
    ingest(conn, token, sid, "PermissionRequest", call_key=key, tool_name=tool, agent_id=agent)
    row = session_row(conn, sid)
    return sid, max(m["id"] for m in row["markers"]), row["generation"]


def needs_answer(conn, question: dict = FRUIT, *, session=None) -> tuple[int, int, int]:
    sid, token = session or new_session(conn)
    ingest(conn, token, sid, "PreToolUse", call_key="q1", tool_name="AskUserQuestion",
           questions=[question])
    row = session_row(conn, sid)
    return sid, row["markers"][0]["id"], row["generation"]


def several(conn) -> tuple[int, int, int]:
    """A session asked a single-select question, then a multi-select one."""
    sid, token = new_session(conn, "several")
    ingest(conn, token, sid, "PreToolUse", call_key="q2", tool_name="AskUserQuestion",
           questions=[FRUIT, PETS])
    row = session_row(conn, sid)
    return sid, row["markers"][0]["id"], row["generation"]


def answer_all(conn, sid: int, marker_id: int, generation: int, answers_) -> tuple[int, dict]:
    return call(conn, "POST", f"/api/sessions/{sid}/answers", TELEGRAM_TOKEN,
                {"marker_id": marker_id, "generation": generation, "answers": answers_})


def press(conn, sid: int, marker_id: int, choice: str, generation: int, *,
          token: str = TELEGRAM_TOKEN, **extra) -> tuple[int, dict]:
    return call(conn, "POST", f"/api/sessions/{sid}/answers", token,
                {"marker_id": marker_id, "choice": choice, "generation": generation, **extra})


def reopen(conn, sid: int, marker_id: int, generation: int) -> bool:
    done = answers.reopen(conn, sid, marker_id, generation, NOW)
    conn.commit()
    return done


def consume(conn, sid: int, marker_id: int, choice: str, generation: int) -> dict:
    out = answers.consume(conn, sid, marker_id, choice, generation, NOW)
    conn.commit()
    return out


def offer_of(conn, sid: int) -> dict:
    return answers.offer(session_row(conn, sid))


BASH_BUTTONS = [
    {"choice": "allow", "label": "Yes"},
    {"choice": "always", "label": "Yes, always (option 2)"},
    {"choice": "deny", "label": "No"},
]


# --- compare-and-set ------------------------------------------------------------------------


def test_double_tap_consumes_once(conn, conn_factory, monkeypatch):
    sid, marker_id, gen = needs_permission(conn, tool="Bash")
    both_read = threading.Barrier(2, timeout=10)
    real_expect = dialog_keys.expect_for

    def after_the_read(*args):
        both_read.wait()  # both presses passed the read before either writes
        return real_expect(*args)

    monkeypatch.setattr(dialog_keys, "expect_for", after_the_read)
    results = []

    def press_once():
        c = conn_factory()
        try:
            results.append(answers.consume(c, sid, marker_id, "allow", gen, NOW))
            c.commit()
        except answers.NotOpen:
            results.append("not open")
            c.rollback()

    threads = [threading.Thread(target=press_once) for _ in range(2)]
    [t.start() for t in threads]
    [t.join() for t in threads]
    assert sorted(results, key=str).count("not open") == 1 and len(results) == 2
    assert [e["type"] for e in events_of(conn, sid)].count("core.answered") == 1


def test_a_press_racing_a_panel_answer_loses(conn):
    sid, marker_id, gen = needs_permission(conn)
    assert press(conn, sid, marker_id, "allow", gen, token=PANEL_TOKEN) == (
        200, {"keys": "1", "expect": "Yes"})
    assert press(conn, sid, marker_id, "deny", gen) == (409, NOT_OPEN)
    assert session_row(conn, sid)["state"] == "running"


def test_a_stale_button_never_answers_a_newer_dialog(conn):
    sid, token = new_session(conn)
    needs_permission(conn, session=(sid, token), key="k1")
    ingest(conn, token, sid, "PostToolUse", call_key="k1", tool_name="Bash")
    _, newer, gen = needs_permission(conn, session=(sid, token), key="k2")
    assert newer == 2
    with pytest.raises(answers.NotOpen):
        answers.consume(conn, sid, 1, "allow", gen, NOW)
    conn.rollback()
    row = session_row(conn, sid)
    assert row["state"] == "needs_input"
    assert [m["id"] for m in row["markers"]] == [2]


def test_an_external_session_offers_no_buttons(conn):
    sid, token = new_session(conn, origin="external")
    needs_permission(conn, session=(sid, token))
    ingest(conn, token, sid, "Notification", notification_type="permission_prompt",
           message="Claude needs your permission to use Bash")
    assert offer_of(conn, sid) == {"buttons": [], "reason": "Answer in the terminal"}
    with pytest.raises(answers.NotOpen):
        answers.consume(conn, sid, 1, "allow", 0, NOW)
    conn.rollback()
    assert [m["id"] for m in session_row(conn, sid)["markers"]] == [1]
    [message] = [n for n in notifications(conn) if n["kind"] == "needs_input"]
    assert message["callbacks"] == []


def test_reopen_restores_the_marker_only_while_nothing_moved_on(conn):
    # consume, then reopen: the same marker and the same buttons; a second reopen is refused
    sid, token = new_session(conn, "one")
    _, marker_id, gen = needs_permission(conn, session=(sid, token))
    before = offer_of(conn, sid)
    consume(conn, sid, marker_id, "allow", gen)
    row = session_row(conn, sid)
    assert (row["state"], row["markers"]) == ("running", [])
    assert reopen(conn, sid, marker_id, gen) is True
    row = session_row(conn, sid)
    assert (row["state"], row["needs_input_kind"]) == ("needs_input", "permission")
    assert [m["id"] for m in row["markers"]] == [marker_id]
    assert offer_of(conn, sid) == before == {"buttons": BASH_BUTTONS, "reason": None}
    assert reopen(conn, sid, marker_id, gen) is False

    # a PostToolUse after the press: the dialog was answered on the Mac
    consume(conn, sid, marker_id, "allow", gen)
    consumed = session_row(conn, sid)
    ingest(conn, token, sid, "PostToolUse", call_key="k1", tool_name="Bash")
    after = session_row(conn, sid)
    assert [after[k] for k in ("state", "markers", "marker_seq")] == [
        consumed[k] for k in ("state", "markers", "marker_seq")]
    assert reopen(conn, sid, marker_id, gen) is False

    # a newer dialog after the press
    sid, token = new_session(conn, "two")
    _, marker_id, gen = needs_permission(conn, session=(sid, token))
    consume(conn, sid, marker_id, "allow", gen)
    needs_permission(conn, session=(sid, token), key="k2")
    assert reopen(conn, sid, marker_id, gen) is False
    assert [m["id"] for m in session_row(conn, sid)["markers"]] == [2]

    # the consumed marker is not the newest one ever handed out
    sid, token = new_session(conn, "three")
    _, first, gen = needs_permission(conn, session=(sid, token), key="k1", agent="a1")
    needs_permission(conn, session=(sid, token), key="k2", agent="a2")
    ingest(conn, token, sid, "PostToolUse", call_key="k2", tool_name="Bash", agent_id="a2")
    assert session_row(conn, sid)["marker_seq"] == 2
    consume(conn, sid, first, "allow", gen)
    assert reopen(conn, sid, first, gen) is True
    assert [m["id"] for m in session_row(conn, sid)["markers"]] == [first]

    # a deny leaves the session idle, and its reopen restores it too
    sid, token = new_session(conn, "four")
    _, marker_id, gen = needs_permission(conn, session=(sid, token))
    consume(conn, sid, marker_id, "deny", gen)
    assert session_row(conn, sid)["state"] == "idle"
    assert reopen(conn, sid, marker_id, gen) is True
    assert session_row(conn, sid)["state"] == "needs_input"
    assert [e["type"] for e in events_of(conn, sid)][-2:] == ["core.answered", "core.reopened"]


def test_the_answer_carries_the_label_to_expect(conn):
    sid, marker_id, gen = needs_permission(conn)
    assert press(conn, sid, marker_id, "always", gen) == (200, {"keys": "2", "expect": "Yes, and "})
    [answered] = [e for e in events_of(conn, sid) if e["type"] == "core.answered"]
    payload = answered["payload"]
    assert {k: payload[k] for k in ("generation", "marker_id", "choice", "marker_seq")} == {
        "generation": gen, "marker_id": marker_id, "choice": "always", "marker_seq": 1}
    assert (payload["marker"]["id"], payload["marker"]["tool_name"]) == (marker_id, "Bash")

    long_label = "A rather long option label that the TUI draws in full"
    question = {"question": "Pick", "options": ["Short", long_label], "multi_select": False}
    sid, marker_id, gen = needs_answer(conn, question, session=new_session(conn, "q"))
    assert press(conn, sid, marker_id, "1", gen) == (
        200, {"keys": "2", "expect": long_label[:24]})


def test_a_marker_gone_or_session_moved_on_or_ended_is_not_open(conn):
    # PostToolUse cleared it
    sid, token = new_session(conn, "one")
    _, marker_id, gen = needs_permission(conn, session=(sid, token))
    ingest(conn, token, sid, "PostToolUse", call_key="k1", tool_name="Bash")
    assert press(conn, sid, marker_id, "allow", gen) == (409, NOT_OPEN)

    # a resume bumped the generation
    sid, token = new_session(conn, "two")
    needs_permission(conn, session=(sid, token))
    assert sessions.end_session(conn, sid, "exited", exit_status=0, now=NOW)
    conn.commit()
    assert call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN, {})[0] == 201
    ingest(conn, token, sid, "PermissionRequest", generation=1, call_key="k2", tool_name="Bash")
    marker_id = session_row(conn, sid)["markers"][0]["id"]
    assert press(conn, sid, marker_id, "allow", 0) == (409, NOT_OPEN)
    assert press(conn, sid, marker_id, "allow", 1)[0] == 200

    # the session ended
    sid, token = new_session(conn, "three")
    _, marker_id, gen = needs_permission(conn, session=(sid, token))
    assert sessions.end_session(conn, sid, "exited", exit_status=0, now=NOW)
    conn.commit()
    assert press(conn, sid, marker_id, "allow", gen) == (409, NOT_OPEN)

    assert press(conn, 999999, 1, "allow", 0)[0] == 404


def test_two_open_markers_offer_no_buttons(conn):
    sid, token = new_session(conn)
    needs_permission(conn, session=(sid, token), key="k1", agent="a1")
    needs_permission(conn, session=(sid, token), key="k2", agent="a2")
    assert offer_of(conn, sid) == {"buttons": [], "reason": "Answer in the panel"}
    assert press(conn, sid, 1, "allow", 0) == (409, NOT_OPEN)
    assert press(conn, sid, 2, "allow", 0) == (409, NOT_OPEN)
    assert len(session_row(conn, sid)["markers"]) == 2


def test_ask_user_question_offers_options_plus_other_and_a_form_for_the_rest(conn):
    sid, marker_id, gen = needs_answer(conn, session=new_session(conn, "single"))
    assert offer_of(conn, sid) == {"buttons": [
        {"choice": "0", "label": "Apple"}, {"choice": "1", "label": "Banana"},
        {"choice": "2", "label": "Cherry"}, {"choice": "other", "label": "Other..."},
    ], "reason": None}
    assert press(conn, sid, marker_id, "1", gen) == (200, {"keys": "2", "expect": "Banana"})

    sid, marker_id, gen = needs_answer(conn, PETS, session=new_session(conn, "multi"))
    assert offer_of(conn, sid) == {"buttons": [], "reason": None, "questions": [
        {"text": "Which pets?", "options": ["Cat", "Dog", "Fish"], "multi": True}]}
    assert press(conn, sid, marker_id, "0", gen) == (409, NOT_OPEN)

    sid, marker_id, gen = several(conn)
    assert offer_of(conn, sid)["questions"] == [
        {"text": "Which fruit?", "options": ["Apple", "Banana", "Cherry"], "multi": False},
        {"text": "Which pets?", "options": ["Cat", "Dog", "Fish"], "multi": True}]


def test_a_whole_answer_types_every_question_and_the_review_submit(conn):
    sid, marker_id, gen = several(conn)
    status, out = answer_all(conn, sid, marker_id, gen,
                             [{"picks": [1]}, {"picks": [0, 2], "other": "Hammer"}])
    down = "\x1b[B"
    assert (status, out) == (200, {"keys": "2" + "13" + down * 3 + "Hammer" + down + "\r1",
                                   "expect": "Which fruit?"})
    row = session_row(conn, sid)
    assert (row["state"], row["markers"]) == ("running", [])
    (event,) = [e for e in events_of(conn, sid) if e["type"] == "core.answered"]
    assert {k: event["payload"][k] for k in ("choice", "picks", "other")} == {
        "choice": "form", "picks": [[1], [0, 2]], "other": [False, True]}
    assert "Hammer" not in json.dumps([e["payload"] for e in events_of(conn, sid)])
    # consumed once: a second answer finds nothing open
    assert answer_all(conn, sid, marker_id, gen, [{"picks": [1]}, {"picks": [0]}]) == (
        409, NOT_OPEN)


def test_a_whole_answer_reopens_like_a_press(conn):
    sid, marker_id, gen = several(conn)
    assert answer_all(conn, sid, marker_id, gen, [{"picks": [0]}, {"picks": [1]}])[0] == 200
    assert reopen(conn, sid, marker_id, gen)
    row = session_row(conn, sid)
    assert row["state"] == "needs_input"
    assert [m["id"] for m in row["markers"]] == [marker_id]


@pytest.mark.parametrize("answers_", [
    "x", [], [{"picks": [0]}] * 5, [{"picks": "0"}, {"picks": [0]}],
    [{"picks": [True]}, {"picks": [0]}], [{"picks": [0], "x": 1}, {"picks": [0]}],
    [{"picks": [0]}, {"other": " "}], [{"picks": [0]}, {"other": "a\nb"}],
    [{"picks": [0]}, {"other": "\x1b[B"}], [{"picks": [0]}, {"other": "x" * 1001}],
])
def test_a_whole_answer_of_the_wrong_shape_is_refused(conn, answers_):
    sid, marker_id, gen = several(conn)
    assert answer_all(conn, sid, marker_id, gen, answers_)[0] == 400
    assert session_row(conn, sid)["state"] == "needs_input"


@pytest.mark.parametrize("answers_", [
    [{"picks": [0]}],  # one answer for two questions
    [{"picks": [0, 1]}, {"picks": [0]}],  # two picks on a single-select question
    [{"picks": [0], "other": "x"}, {"picks": [0]}],
    [{"picks": [3]}, {"picks": [0]}],  # past the options
    [{"picks": [0]}, {"picks": []}],  # a multi-select question left empty
])
def test_a_whole_answer_that_does_not_fit_the_questions_is_refused(conn, answers_):
    sid, marker_id, gen = several(conn)
    status, out = answer_all(conn, sid, marker_id, gen, answers_)
    assert (status, out) == (400, {"detail": "the answer does not fit the questions"})
    assert session_row(conn, sid)["state"] == "needs_input"


def test_a_whole_answer_needs_a_form_marker_and_the_right_one(conn):
    sid, marker_id, gen = needs_answer(conn)  # one single-select question: buttons, no form
    assert answer_all(conn, sid, marker_id, gen, [{"picks": [0]}]) == (409, NOT_OPEN)
    sid, marker_id, gen = several(conn)
    assert answer_all(conn, sid, marker_id + 1, gen, [{"picks": [0]}, {"picks": [0]}]) == (
        409, NOT_OPEN)
    assert answer_all(conn, sid, marker_id, gen + 1, [{"picks": [0]}, {"picks": [0]}]) == (
        409, NOT_OPEN)


def test_a_form_with_a_menu_past_row_9_points_to_the_panel(conn):
    wide = {"question": "Which?", "options": [str(i) for i in range(9)], "multi_select": True}
    sid, _, _ = needs_answer(conn, wide)
    assert offer_of(conn, sid) == {"buttons": [], "reason": "Answer in the panel"}


def test_a_form_notice_carries_one_answer_button(conn):
    sid, marker_id, _ = several(conn)
    (marker,) = answers.states.markers_from_rows(session_row(conn, sid)["markers"])
    assert answers.callbacks_for(sid, marker) == [
        {"text": "Answer", "data": f"aq:{sid}:{marker_id}:go", "style": "primary"}]


def test_permission_request_for_ask_user_question_offers_no_allow_deny(conn):
    sid, token = new_session(conn)
    needs_answer(conn, session=(sid, token))
    ingest(conn, token, sid, "PermissionRequest", call_key="q1", tool_name="AskUserQuestion")
    row = session_row(conn, sid)
    assert [m["kind"] for m in row["markers"]] == ["question"]
    choices = [b["choice"] for b in answers.offer(row)["buttons"]]
    assert choices == ["0", "1", "2", "other"]
    assert press(conn, sid, row["markers"][0]["id"], "allow", 0) == (409, NOT_OPEN)
    hand_made = Marker(id=5, kind="permission", call_key="q1", agent_id=None,
                       tool_name="AskUserQuestion", options=(), multi=False, notified=True)
    assert answers.callbacks_for(sid, hand_made) == []


def test_callback_data_from_real_keys_stays_under_64_bytes():
    m = Marker(id=99999, kind="permission", call_key="a" * 64, agent_id="agent-" + "f" * 32,
               tool_name="Bash", options=(), multi=False, notified=True)
    callbacks = answers.callbacks_for(9_999_999, m)
    assert len(callbacks) == 3
    assert all(len(cb["data"].encode()) < 64 for cb in callbacks)
    q = Marker(id=2**31 - 1, kind="question", call_key="q", agent_id=None,
               tool_name="AskUserQuestion", options=("a", "b", "c", "d"), multi=False,
               notified=True)
    assert all(len(cb["data"].encode()) < 64 for cb in answers.callbacks_for(2**31 - 1, q))


def test_reply_lookup_prefers_the_other_prompt_mapping(conn):
    sid, marker_id, _ = needs_answer(conn)
    conn.execute("INSERT INTO telegram_chats (chat_id, title, linked_by) VALUES (1001, 't', 'panel')")
    row_id, _ = db.insert_notification(conn, "T", "x", session_id=sid, dedupe_key="n1")
    conn.execute("UPDATE notification_deliveries SET telegram_message_id = 500, "
                 "delivered_at = now() WHERE notification_id = %s", (row_id,))
    conn.commit()
    body = {"chat_id": 1001, "telegram_message_id": 501, "session_id": sid,
            "marker_id": marker_id}
    assert call(conn, "POST", "/api/telegram/prompts", TELEGRAM_TOKEN, body)[0] == 201
    expected = {"session_id": sid, "origin": "platform", "state": "needs_input",
                "needs_input_kind": "question", "open_markers": 1}
    assert call(conn, "GET", "/api/telegram/messages/1001/501", TELEGRAM_TOKEN) == (
        200, {**expected, "other_prompt": {"marker_id": marker_id}})
    assert call(conn, "GET", "/api/telegram/messages/1001/500", TELEGRAM_TOKEN) == (
        200, {**expected, "other_prompt": None})
    assert call(conn, "GET", "/api/telegram/messages/1001/777", TELEGRAM_TOKEN)[0] == 404
    assert call(conn, "GET", f"/api/telegram/messages/1001/{2**63}", TELEGRAM_TOKEN)[0] == 404
    unknown = {**body, "telegram_message_id": 502, "session_id": 999999}
    assert call(conn, "POST", "/api/telegram/prompts", TELEGRAM_TOKEN, unknown)[0] == 404
    assert call(conn, "POST", "/api/telegram/prompts", TELEGRAM_TOKEN,
                {**body, "marker_id": "1"})[0] == 400


def test_esc_on_ask_user_question_closes_its_marker_so_a_late_press_types_nothing(conn):
    sid, token = new_session(conn)
    _, marker_id, gen = needs_answer(conn, session=(sid, token))
    ingest(conn, token, sid, "Notification", notification_type="idle_prompt",
           message="Claude is waiting for your input")
    assert session_row(conn, sid)["markers"] == []
    with pytest.raises(answers.NotOpen):
        answers.consume(conn, sid, marker_id, "0", gen, NOW)
    conn.rollback()


def test_other_requires_text_and_returns_the_free_text_option_keys(conn):
    sid, marker_id, gen = needs_answer(conn)
    assert press(conn, sid, marker_id, "other", gen)[0] == 400
    assert press(conn, sid, marker_id, "other", gen, text=" ")[0] == 400
    assert press(conn, sid, marker_id, "other", gen, text=["x"])[0] == 400
    assert session_row(conn, sid)["state"] == "needs_input"
    assert press(conn, sid, marker_id, "other", gen, text="purple dots") == (
        200, {"keys": "4", "expect": "Type something."})
    assert "purple dots" not in json.dumps([e["payload"] for e in events_of(conn, sid)])


def test_an_elicitation_offers_its_values_and_a_boolean_yes_no(conn):
    sid, token = new_session(conn, "enum")
    needs_permission(conn, "mcp__probe3__ask_choice", session=(sid, token))
    ingest(conn, token, sid, "Elicitation", server_name="probe3", message="Pick a color",
           elicitation_field={"name": "color", "kind": "enum",
                              "values": ["red", "green", "blue"]})
    row = session_row(conn, sid)
    assert [m["kind"] for m in row["markers"]] == ["elicitation"]
    assert [b["label"] for b in answers.offer(row)["buttons"]] == ["red", "green", "blue"]
    [message] = [n for n in notifications(conn) if n["session_id"] == sid]
    marker_id = row["markers"][0]["id"]
    assert [c["data"] for c in message["callbacks"]] == [
        f"ans:{sid}:{marker_id}:{i}" for i in range(3)]
    assert press(conn, sid, marker_id, "1", 0) == (
        200, {"keys": "\x1b[C\x1b[B \x1b[B\r", "expect": "Decline"})

    sid, token = new_session(conn, "flag")
    ingest(conn, token, sid, "Elicitation", server_name="probe3", message="Confirm?",
           elicitation_field={"name": "confirm", "kind": "boolean", "values": ["true", "false"]})
    assert offer_of(conn, sid)["buttons"] == [
        {"choice": "0", "label": "Yes"}, {"choice": "1", "label": "No"}]
    marker_id = session_row(conn, sid)["markers"][0]["id"]
    assert press(conn, sid, marker_id, "1", 0) == (
        200, {"keys": "  \x1b[B\r", "expect": "Decline"})

    sid, token = new_session(conn, "form")
    ingest(conn, token, sid, "Elicitation", server_name="probe3", message="Fill the form")
    assert offer_of(conn, sid) == {"buttons": [], "reason": "Answer in the panel"}


def test_the_needs_input_message_carries_answer_buttons_for_one_mapped_marker(conn):
    sid, token = new_session(conn)
    _, marker_id, _ = needs_permission(conn, session=(sid, token))
    ingest(conn, token, sid, "Notification", notification_type="permission_prompt",
           message="Claude needs your permission to use Bash")
    [message] = notifications(conn)
    assert message["callbacks"] == [
        {"text": "Yes", "data": f"ans:{sid}:{marker_id}:allow", "style": "success"},
        {"text": "Yes, always (option 2)", "data": f"ans:{sid}:{marker_id}:always"},
        {"text": "No", "data": f"ans:{sid}:{marker_id}:deny", "style": "danger"},
    ]
    # a second dialog: its message says nothing a button could answer
    needs_permission(conn, session=(sid, token), key="k2")
    ingest(conn, token, sid, "Notification", notification_type="permission_prompt",
           message="Claude needs your permission to use Bash")
    assert [n["callbacks"] for n in notifications(conn)][1] == []


def test_the_needs_input_message_of_a_form_carries_its_answer_button(conn):
    sid, token = new_session(conn)
    ingest(conn, token, sid, "PreToolUse", call_key="q2", tool_name="AskUserQuestion",
           questions=[FRUIT, PETS])
    marker_id = session_row(conn, sid)["markers"][0]["id"]
    ingest(conn, token, sid, "Notification", notification_type="permission_prompt",
           message="Claude needs your input")
    [message] = notifications(conn)
    assert message["callbacks"] == [
        {"text": "Answer", "data": f"aq:{sid}:{marker_id}:go", "style": "primary"}]
    assert message["quote"] == "Which fruit?\nWhich pets?"


def test_get_session_includes_the_offer(conn):
    sid, _, _ = needs_permission(conn)
    status, out = call(conn, "GET", f"/api/sessions/{sid}", PANEL_TOKEN)
    assert status == 200
    assert out["answer"] == {"buttons": BASH_BUTTONS, "reason": None}


def test_answer_routes_need_owner_scope(conn):
    sid, token = new_session(conn)
    needs_permission(conn, session=(sid, token))
    assert [r.scope for r in answers.ROUTES] == ["owner"] * 4
    body = {"marker_id": 1, "choice": "allow", "generation": 0}
    for method, path, payload in (
        ("POST", f"/api/sessions/{sid}/answers", body),
        ("POST", f"/api/sessions/{sid}/answers/1/reopen", {"generation": 0}),
        ("GET", "/api/telegram/messages/1001/1", None),
        ("POST", "/api/telegram/prompts",
         {"chat_id": 1001, "telegram_message_id": 1, "session_id": sid, "marker_id": 1}),
    ):
        assert call(conn, method, path, token, payload) == (
            403, {"detail": "owner scope required"}), path
    assert len(session_row(conn, sid)["markers"]) == 1
    assert call(conn, "POST", f"/api/sessions/{sid}/answers/1/reopen", TELEGRAM_TOKEN,
                {"generation": 0}) == (200, {"reopened": False})
