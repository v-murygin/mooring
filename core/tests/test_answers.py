"""Answers as decisions: the offer, the compare-and-set consume, reopen and the Telegram lookups."""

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

from wm_core import answers, db, http, sessions
from wm_core.states import Marker, Question

NOW = http.utcnow()
FRUIT = {"question": "Which fruit?", "options": ["Apple", "Banana", "Cherry"], "multi": False}
PETS = {"question": "Which pets?", "options": ["Cat", "Dog", "Fish"], "multi": True}
NOT_OPEN = {"detail": "This question is no longer open"}
DECISIONS = ["allow", "allow_always", "deny"]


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


def needs_approval(conn, *, session=None, request_id: str = "r1", options=DECISIONS,
                   tool: str = "Bash") -> tuple[int, int, int]:
    """A session with a permission marker made from an `agent.approval`."""
    sid, token = session or new_session(conn)
    ingest(conn, token, sid, "agent.approval", request_id=request_id, kind="command",
           tool_name=tool, call_key=request_id, options=options)
    row = session_row(conn, sid)
    return sid, max(m["id"] for m in row["markers"]), row["generation"]


def needs_answer(conn, *questions: dict, session=None, request_id: str = "q1"
                 ) -> tuple[int, int, int]:
    """A session with a question marker made from an `agent.question`."""
    sid, token = session or new_session(conn)
    ingest(conn, token, sid, "agent.question", request_id=request_id,
           questions=list(questions) or [FRUIT])
    row = session_row(conn, sid)
    return sid, row["markers"][0]["id"], row["generation"]


def several(conn) -> tuple[int, int, int]:
    """A session asked a single-select question and a multi-select one."""
    return needs_answer(conn, FRUIT, PETS, session=new_session(conn, "several"))


def answer_all(conn, sid: int, marker_id: int, generation: int, answers_) -> tuple[int, dict]:
    return call(conn, "POST", f"/api/sessions/{sid}/answers", TELEGRAM_TOKEN,
                {"marker_id": marker_id, "generation": generation, "answers": answers_})


def press(conn, sid: int, marker_id: int, decision, generation: int, *,
          token: str = TELEGRAM_TOKEN) -> tuple[int, dict]:
    return call(conn, "POST", f"/api/sessions/{sid}/answers", token,
                {"marker_id": marker_id, "decision": decision, "generation": generation})


def reopen(conn, sid: int, marker_id: int, generation: int) -> bool:
    done = answers.reopen(conn, sid, marker_id, generation, NOW)
    conn.commit()
    return done


def consume(conn, sid: int, marker_id: int, decision: str, generation: int) -> dict:
    out = answers.consume(conn, sid, marker_id, decision, generation, NOW)
    conn.commit()
    return out


def offer_of(conn, sid: int) -> dict:
    return answers.offer(session_row(conn, sid))


BUTTONS = [{"decision": "allow"}, {"decision": "allow_always"}, {"decision": "deny"}]


# --- decisions and the compare-and-set ------------------------------------------------------


def test_answer_returns_decision(conn):
    sid, marker_id, gen = needs_approval(conn)
    assert press(conn, sid, marker_id, "allow_always", gen, token=PANEL_TOKEN) == (
        200, {"request_id": "r1", "decision": "allow_always"})
    row = session_row(conn, sid)
    assert (row["state"], row["markers"], row["needs_input_kind"]) == ("running", [], None)
    [answered] = [e for e in events_of(conn, sid) if e["type"] == "core.answered"]
    payload = answered["payload"]
    assert {k: payload[k] for k in ("generation", "marker_id", "decision", "marker_seq")} == {
        "generation": gen, "marker_id": marker_id, "decision": "allow_always", "marker_seq": 1}
    assert (payload["marker"]["id"], payload["marker"]["request_id"]) == (marker_id, "r1")


def test_a_deny_leaves_the_session_running(conn):
    sid, marker_id, gen = needs_approval(conn)
    assert press(conn, sid, marker_id, "deny", gen) == (
        200, {"request_id": "r1", "decision": "deny"})
    assert session_row(conn, sid)["state"] == "running"


def test_decision_not_offered_is_400(conn):
    sid, marker_id, gen = needs_approval(conn, options=["allow", "deny"])
    for decision in ("allow_always", "yes", "", None, 1, ["allow"]):
        assert press(conn, sid, marker_id, decision, gen)[0] == 400, decision
    row = session_row(conn, sid)
    assert (row["state"], len(row["markers"])) == ("needs_input", 1)
    assert press(conn, sid, marker_id, "allow", gen)[0] == 200


def test_a_body_with_both_or_neither_is_400(conn):
    sid, marker_id, gen = needs_approval(conn)
    path = f"/api/sessions/{sid}/answers"
    base = {"marker_id": marker_id, "generation": gen}
    assert call(conn, "POST", path, TELEGRAM_TOKEN, base)[0] == 400
    both = {**base, "decision": "allow", "answers": [{"picks": [0]}]}
    assert call(conn, "POST", path, TELEGRAM_TOKEN, both)[0] == 400
    assert session_row(conn, sid)["state"] == "needs_input"


def test_double_tap_consumes_once(conn, conn_factory, monkeypatch):
    sid, marker_id, gen = needs_approval(conn)
    both_read = threading.Barrier(2, timeout=10)
    real_open = answers._open_marker

    def after_the_read(*args):
        marker = real_open(*args)
        both_read.wait()  # both presses passed the read before either writes
        return marker

    monkeypatch.setattr(answers, "_open_marker", after_the_read)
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


def test_second_answer_conflicts(conn):
    sid, marker_id, gen = needs_approval(conn)
    assert press(conn, sid, marker_id, "allow", gen, token=PANEL_TOKEN)[0] == 200
    assert press(conn, sid, marker_id, "deny", gen) == (409, NOT_OPEN)
    assert session_row(conn, sid)["state"] == "running"


def test_a_stale_button_never_answers_a_newer_dialog(conn):
    sid, token = new_session(conn)
    needs_approval(conn, session=(sid, token), request_id="r1")
    ingest(conn, token, sid, "agent.resolved", request_id="r1")
    _, newer, gen = needs_approval(conn, session=(sid, token), request_id="r2")
    assert newer == 2
    with pytest.raises(answers.NotOpen):
        answers.consume(conn, sid, 1, "allow", gen, NOW)
    conn.rollback()
    row = session_row(conn, sid)
    assert row["state"] == "needs_input"
    assert [m["id"] for m in row["markers"]] == [2]


def test_external_session_refused(conn):
    sid, token = new_session(conn, origin="external")
    _, marker_id, gen = needs_approval(conn, session=(sid, token))
    assert offer_of(conn, sid) == {"buttons": [], "reason": "Answer in the terminal"}
    assert press(conn, sid, marker_id, "allow", gen) == (
        409, {"detail": "Answer in the terminal"})
    assert answer_all(conn, sid, marker_id, gen, [{"picks": [0]}]) == (
        409, {"detail": "Answer in the terminal"})
    assert [m["id"] for m in session_row(conn, sid)["markers"]] == [marker_id]
    [message] = [n for n in notifications(conn) if n["kind"] == "needs_input"]
    assert message["callbacks"] == []


def test_a_marker_without_a_request_is_not_answerable(conn):
    # a hook record's marker has no adapter request behind it
    sid, token = new_session(conn)
    ingest(conn, token, sid, "PermissionRequest", call_key="k1", tool_name="Bash")
    row = session_row(conn, sid)
    assert offer_of(conn, sid) == {"buttons": [], "reason": "Answer in the panel"}
    assert press(conn, sid, row["markers"][0]["id"], "allow", 0) == (409, NOT_OPEN)


def test_reopen_restores_marker(conn):
    # consume, then reopen: the same marker and the same buttons; a second reopen is refused
    sid, token = new_session(conn, "one")
    _, marker_id, gen = needs_approval(conn, session=(sid, token))
    before = offer_of(conn, sid)
    assert consume(conn, sid, marker_id, "allow", gen) == {
        "request_id": "r1", "decision": "allow"}
    row = session_row(conn, sid)
    assert (row["state"], row["markers"]) == ("running", [])
    assert reopen(conn, sid, marker_id, gen) is True
    row = session_row(conn, sid)
    assert (row["state"], row["needs_input_kind"]) == ("needs_input", "permission")
    assert [m["id"] for m in row["markers"]] == [marker_id]
    assert offer_of(conn, sid) == before == {"buttons": BUTTONS, "reason": None}
    assert reopen(conn, sid, marker_id, gen) is False

    # the agent resolved it after the answer: the decision was delivered
    consume(conn, sid, marker_id, "allow", gen)
    ingest(conn, token, sid, "agent.resolved", request_id="r1")
    assert reopen(conn, sid, marker_id, gen) is False

    # a newer dialog after the answer
    sid, token = new_session(conn, "two")
    _, marker_id, gen = needs_approval(conn, session=(sid, token))
    consume(conn, sid, marker_id, "allow", gen)
    needs_approval(conn, session=(sid, token), request_id="r2")
    assert reopen(conn, sid, marker_id, gen) is False
    assert [m["id"] for m in session_row(conn, sid)["markers"]] == [2]

    # a deny reopens too, and the log shows both
    sid, token = new_session(conn, "three")
    _, marker_id, gen = needs_approval(conn, session=(sid, token))
    consume(conn, sid, marker_id, "deny", gen)
    assert reopen(conn, sid, marker_id, gen) is True
    assert session_row(conn, sid)["state"] == "needs_input"
    assert [e["type"] for e in events_of(conn, sid)][-2:] == ["core.answered", "core.reopened"]


def test_a_whole_answer_reopens_like_a_decision(conn):
    sid, marker_id, gen = several(conn)
    assert answer_all(conn, sid, marker_id, gen, [{"picks": [0]}, {"picks": [1]}])[0] == 200
    assert reopen(conn, sid, marker_id, gen)
    row = session_row(conn, sid)
    assert row["state"] == "needs_input"
    assert [m["id"] for m in row["markers"]] == [marker_id]


def test_a_marker_gone_or_session_moved_on_or_ended_is_not_open(conn):
    # the agent resolved it
    sid, token = new_session(conn, "one")
    _, marker_id, gen = needs_approval(conn, session=(sid, token))
    ingest(conn, token, sid, "agent.resolved", request_id="r1")
    assert press(conn, sid, marker_id, "allow", gen) == (409, NOT_OPEN)

    # a resume bumped the generation
    sid, token = new_session(conn, "two")
    needs_approval(conn, session=(sid, token))
    assert sessions.end_session(conn, sid, "exited", exit_status=0, now=NOW)
    conn.commit()
    assert call(conn, "POST", f"/api/sessions/{sid}/resume", PANEL_TOKEN, {})[0] == 201
    ingest(conn, token, sid, "agent.approval", generation=1, request_id="r2", kind="command",
           tool_name="Bash", options=DECISIONS)
    marker_id = session_row(conn, sid)["markers"][0]["id"]
    assert press(conn, sid, marker_id, "allow", 0) == (409, NOT_OPEN)
    assert press(conn, sid, marker_id, "allow", 1)[0] == 200

    # the session ended
    sid, token = new_session(conn, "three")
    _, marker_id, gen = needs_approval(conn, session=(sid, token))
    assert sessions.end_session(conn, sid, "exited", exit_status=0, now=NOW)
    conn.commit()
    assert press(conn, sid, marker_id, "allow", gen) == (409, NOT_OPEN)

    assert press(conn, 999999, 1, "allow", 0)[0] == 404


def test_two_open_markers_offer_no_buttons(conn):
    sid, token = new_session(conn)
    needs_approval(conn, session=(sid, token), request_id="r1")
    needs_approval(conn, session=(sid, token), request_id="r2")
    assert offer_of(conn, sid) == {"buttons": [], "reason": "Answer in the panel"}
    assert press(conn, sid, 1, "allow", 0) == (409, NOT_OPEN)
    assert press(conn, sid, 2, "allow", 0) == (409, NOT_OPEN)
    assert len(session_row(conn, sid)["markers"]) == 2


# --- questions ------------------------------------------------------------------------------


def test_a_question_is_offered_as_a_form(conn):
    sid, marker_id, gen = needs_answer(conn, session=new_session(conn, "single"))
    assert offer_of(conn, sid) == {"buttons": [], "reason": None, "questions": [
        {"text": "Which fruit?", "options": ["Apple", "Banana", "Cherry"], "multi": False}]}
    assert press(conn, sid, marker_id, "allow", gen) == (409, NOT_OPEN)

    sid, _, _ = several(conn)
    assert offer_of(conn, sid)["questions"] == [
        {"text": "Which fruit?", "options": ["Apple", "Banana", "Cherry"], "multi": False},
        {"text": "Which pets?", "options": ["Cat", "Dog", "Fish"], "multi": True}]


def test_form_answers_map_to_labels(conn):
    sid, marker_id, gen = several(conn)
    status, out = answer_all(conn, sid, marker_id, gen,
                             [{"picks": [1]}, {"picks": [0, 2], "other": "Hammer"}])
    assert (status, out) == (200, {"request_id": "q1", "answers": {
        "Which fruit?": "Banana", "Which pets?": "Cat, Fish, Hammer"}})
    row = session_row(conn, sid)
    assert (row["state"], row["markers"]) == ("running", [])
    (event,) = [e for e in events_of(conn, sid) if e["type"] == "core.answered"]
    assert {k: event["payload"][k] for k in ("picks", "other")} == {
        "picks": [[1], [0, 2]], "other": [False, True]}
    assert "Hammer" not in json.dumps([e["payload"] for e in events_of(conn, sid)])
    # consumed once: a second answer finds nothing open
    assert answer_all(conn, sid, marker_id, gen, [{"picks": [1]}, {"picks": [0]}]) == (
        409, NOT_OPEN)


def test_a_single_choice_the_other_text_and_the_option_order(conn):
    sid, marker_id, gen = needs_answer(conn)
    assert answer_all(conn, sid, marker_id, gen, [{"picks": [], "other": "Kiwi"}]) == (
        200, {"request_id": "q1", "answers": {"Which fruit?": "Kiwi"}})
    sid, marker_id, gen = needs_answer(conn, session=new_session(conn, "two"), request_id="q2")
    assert answer_all(conn, sid, marker_id, gen, [{"picks": [2]}]) == (
        200, {"request_id": "q2", "answers": {"Which fruit?": "Cherry"}})
    sid, marker_id, gen = needs_answer(conn, PETS, session=new_session(conn, "pets"))
    assert answer_all(conn, sid, marker_id, gen, [{"picks": [2, 0]}]) == (
        200, {"request_id": "q1", "answers": {"Which pets?": "Cat, Fish"}})


def test_the_other_text_is_trimmed_and_an_empty_one_is_absent(conn):
    sid, marker_id, gen = needs_answer(conn)
    assert answer_all(conn, sid, marker_id, gen, [{"picks": [], "other": "  Kiwi\n"}]) == (
        200, {"request_id": "q1", "answers": {"Which fruit?": "Kiwi"}})
    # a blank text is no text: the pick alone stands, and a blank text alone is no answer
    sid, marker_id, gen = needs_answer(conn, session=new_session(conn, "two"), request_id="q2")
    assert answer_all(conn, sid, marker_id, gen, [{"picks": [1], "other": "  "}]) == (
        200, {"request_id": "q2", "answers": {"Which fruit?": "Banana"}})
    sid, marker_id, gen = needs_answer(conn, session=new_session(conn, "three"), request_id="q3")
    assert answer_all(conn, sid, marker_id, gen, [{"picks": [], "other": " \t "}])[0] == 400
    # the limit counts the trimmed text
    sid, marker_id, gen = needs_answer(conn, session=new_session(conn, "four"), request_id="q4")
    assert answer_all(conn, sid, marker_id, gen,
                      [{"picks": [], "other": " " + "x" * 1000 + " "}])[0] == 200


@pytest.mark.parametrize("answers_", [
    "x", [], [{"picks": [0]}] * 5, [{"picks": "0"}, {"picks": [0]}],
    [{"picks": [True]}, {"picks": [0]}], [{"picks": [0], "x": 1}, {"picks": [0]}],
    [{"picks": [0]}, {"other": "a\nb"}],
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
    [{"picks": [0]}, {"picks": [1, 1]}],  # the same option twice
])
def test_a_whole_answer_that_does_not_fit_the_questions_is_refused(conn, answers_):
    sid, marker_id, gen = several(conn)
    status, out = answer_all(conn, sid, marker_id, gen, answers_)
    assert (status, out) == (400, {"detail": "the answer does not fit the questions"})
    assert session_row(conn, sid)["state"] == "needs_input"


def test_a_whole_answer_needs_a_question_marker_and_the_right_one(conn):
    sid, marker_id, gen = needs_approval(conn)
    assert answer_all(conn, sid, marker_id, gen, [{"picks": [0]}]) == (409, NOT_OPEN)
    sid, marker_id, gen = several(conn)
    assert answer_all(conn, sid, marker_id + 1, gen, [{"picks": [0]}, {"picks": [0]}]) == (
        409, NOT_OPEN)
    assert answer_all(conn, sid, marker_id, gen + 1, [{"picks": [0]}, {"picks": [0]}]) == (
        409, NOT_OPEN)


def test_an_elicitation_offers_no_buttons(conn):
    sid, token = new_session(conn, "form")
    ingest(conn, token, sid, "Elicitation", server_name="probe3", message="Fill the form")
    assert offer_of(conn, sid) == {"buttons": [], "reason": "Answer in the panel"}


# --- Telegram buttons -----------------------------------------------------------------------


def test_the_approval_buttons_come_from_the_markers_decisions(conn):
    sid, marker_id, _ = needs_approval(conn, options=["allow", "deny"], tool="Edit")
    [message] = notifications(conn)
    assert message["callbacks"] == [
        {"text": "Allow", "data": f"ans:{sid}:{marker_id}:allow", "style": "success"},
        {"text": "Deny", "data": f"ans:{sid}:{marker_id}:deny", "style": "danger"},
    ]
    sid, marker_id, _ = needs_approval(conn, session=new_session(conn, "two"), tool="Edit")
    [message] = [n for n in notifications(conn) if n["session_id"] == sid]
    assert [c["data"] for c in message["callbacks"]] == [
        f"ans:{sid}:{marker_id}:{d}" for d in DECISIONS]
    assert message["callbacks"][1] == {
        "text": "Always allow", "data": f"ans:{sid}:{marker_id}:allow_always"}


def test_a_second_dialog_gets_no_buttons(conn):
    sid, token = new_session(conn)
    needs_approval(conn, session=(sid, token), request_id="r1")
    needs_approval(conn, session=(sid, token), request_id="r2")
    assert [n["callbacks"] for n in notifications(conn)][1] == []


def test_a_question_notice_carries_one_answer_button(conn):
    sid, marker_id, _ = several(conn)
    [message] = notifications(conn)
    assert message["callbacks"] == [
        {"text": "Answer", "data": f"aq:{sid}:{marker_id}:go", "style": "primary"}]
    assert message["quote"] == "Which fruit?\nWhich pets?"
    (marker,) = answers.states.markers_from_rows(session_row(conn, sid)["markers"])
    assert answers.callbacks_for(sid, marker) == message["callbacks"]


def test_callback_data_fits_64_bytes():
    m = Marker(id=999_999_999, kind="permission", call_key=None, agent_id=None,
               tool_name="Bash", options=tuple(DECISIONS), multi=False, notified=True,
               request_id="r" * 64)
    callbacks = answers.callbacks_for(999_999_999, m)
    assert len(callbacks) == 3
    assert callbacks[1]["data"] == "ans:999999999:999999999:allow_always"
    assert all(len(cb["data"].encode()) <= 64 for cb in callbacks)
    q = Marker(id=2**31 - 1, kind="question", call_key=None, agent_id=None,
               tool_name="AskUserQuestion", options=(), multi=True, notified=True,
               questions=(Question("Which?", ("a", "b"), True),), request_id="q")
    assert all(len(cb["data"].encode()) <= 64 for cb in answers.callbacks_for(2**31 - 1, q))


def test_callback_data_over_the_limit_is_refused_not_asserted():
    m = Marker(id=1, kind="permission", call_key=None, agent_id=None, tool_name="Bash",
               options=("allow",), multi=False, notified=True, request_id="r1")
    with pytest.raises(ValueError, match="callback_data"):
        answers.callbacks_for(10**60, m)
    q = Marker(id=1, kind="question", call_key=None, agent_id=None, tool_name="AskUserQuestion",
               options=(), multi=True, notified=True,
               questions=(Question("Which?", ("a", "b"), True),), request_id="q")
    with pytest.raises(ValueError, match="callback_data"):
        answers.callbacks_for(10**60, q)


def test_an_unknown_decision_gets_no_button():
    m = Marker(id=1, kind="permission", call_key=None, agent_id=None, tool_name="Bash",
               options=("allow", "rm -rf"), multi=False, notified=True, request_id="r1")
    assert [c["data"] for c in answers.callbacks_for(1, m)] == ["ans:1:1:allow"]


# --- lookups and routes ---------------------------------------------------------------------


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


def test_get_session_includes_the_offer(conn):
    sid, _, _ = needs_approval(conn)
    status, out = call(conn, "GET", f"/api/sessions/{sid}", PANEL_TOKEN)
    assert status == 200
    assert out["answer"] == {"buttons": BUTTONS, "reason": None}


def test_answer_routes_need_owner_scope(conn):
    sid, token = new_session(conn)
    needs_approval(conn, session=(sid, token))
    assert [r.scope for r in answers.ROUTES] == ["owner"] * 4
    body = {"marker_id": 1, "decision": "allow", "generation": 0}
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
