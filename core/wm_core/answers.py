"""Answers: what a needs-input session offers, the compare-and-set that consumes its one open
marker and returns the protocol's answer, the reopen after an undelivered answer, and the
Telegram reply lookup.

An approval is answered with one of the decisions its marker offers (`allow`, `allow_always`,
`deny`); a question with a whole answer, one `{picks, other}` per question. An answer is offered
and accepted only while exactly one marker is open on a platform session. Lock order: the
`sessions` row, then the `session_events` row. Never imports `notify`.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from datetime import datetime

from psycopg.types.json import Jsonb

from . import http, states, telegram_bot

NOT_OPEN = "This question is no longer open"
IN_TERMINAL = "Answer in the terminal"
IN_PANEL = "Answer in the panel"
NOT_OFFERED = "That decision is not offered"
DOES_NOT_FIT = "the answer does not fit the questions"
CALLBACK_MAX_BYTES = 64
# AskUserQuestion's own limit on the questions of one dialog.
MAX_QUESTIONS = 4
# The free text of one question.
OTHER_MAX_CHARS = 1000
ANSWER_LABEL = "Answer"

# The decisions an approval can offer; a marker's options outside this list are not offered.
DECISIONS = ("allow", "allow_always", "deny")
# The label of each decision's Telegram notice button; the go-ahead is green and the refusal red
# (Bot API `InlineKeyboardButton.style`). Only the notice builder (`callbacks_for`) reads the
# labels: each front writes its own for what `offer` returns.
DECISION_LABELS = {"allow": "Allow", "allow_always": "Always allow", "deny": "Deny"}
_STYLES = {"allow": "success", "deny": "danger"}

_BIGINT_MAX = 2**63 - 1


class NotOpen(Exception):
    """The marker is gone, the session moved on, or the session is the owner's own terminal."""


class BadAnswer(Exception):
    """A decision the marker does not offer, or a whole answer that does not fit its questions."""


def _decisions(marker: states.Marker) -> list[str]:
    return [d for d in marker.options if d in DECISIONS]


def _buttons(marker: states.Marker) -> list[dict]:
    """The approval's buttons, from the decisions its marker offers; [] for any other marker."""
    if marker.kind != "permission" or marker.request_id is None:
        return []
    return [{"decision": d} for d in _decisions(marker)]


def form_of(marker: states.Marker) -> list[dict] | None:
    """The questions of a question marker the agent waits on, `[{text, options, multi}]`, else
    None."""
    if (marker.kind != "question" or marker.request_id is None
            or not 1 <= len(marker.questions) <= MAX_QUESTIONS):
        return None
    return [{"text": q.text, "options": list(q.options), "multi": q.multi}
            for q in marker.questions]


def _offer(origin: str, state: str, markers: tuple[states.Marker, ...]) -> dict:
    if origin == "external":
        # the owner's own terminal holds the dialog: nothing here can answer it
        return {"buttons": [], "reason": IN_TERMINAL}
    if state != "needs_input":
        return {"buttons": [], "reason": None}
    if len(markers) != 1:
        return {"buttons": [], "reason": IN_PANEL}
    (marker,) = markers
    if marker.kind == "ask":
        return {"buttons": [], "reason": None}  # answered by a reply
    form = form_of(marker)
    if form is not None:
        return {"buttons": [], "reason": None, "questions": form}
    buttons = _buttons(marker)
    return {"buttons": buttons, "reason": None if buttons else IN_PANEL}


def offer(session: dict) -> dict:
    """`{buttons: [{decision}], reason}` for a session row (`origin`, `state`, `markers`),
    with `questions` for a question answered as a whole (`form_of`)."""
    return _offer(session["origin"], session["state"], states.markers_from_rows(session["markers"]))


def _callback_data(data: str) -> str:
    """`data` when Telegram accepts it as a button's callback_data; ValueError over 64 bytes."""
    if len(data.encode()) > CALLBACK_MAX_BYTES:
        raise ValueError(f"callback_data over Telegram's {CALLBACK_MAX_BYTES} bytes")
    return data


def callbacks_for(session_id: int, marker: states.Marker) -> list[dict]:
    """Telegram inline buttons for `marker`: `[{text, data: "ans:<session>:<marker>:<decision>"}]`
    for an approval's decisions, allow in green and deny in red, or for a question one Answer
    button, `aq:<session>:<marker>:go`, that opens the bot's step-by-step answer."""
    if form_of(marker) is not None:
        return [{"text": ANSWER_LABEL, "data": _callback_data(f"aq:{session_id}:{marker.id}:go"),
                 "style": "primary"}]
    found = []
    for button in _buttons(marker):
        data = _callback_data(f"ans:{session_id}:{marker.id}:{button['decision']}")
        callback = {"text": DECISION_LABELS[button["decision"]], "data": data}
        if button["decision"] in _STYLES:
            callback["style"] = _STYLES[button["decision"]]
        found.append(callback)
    return found


# --- consume and reopen ---------------------------------------------------------------------


def _record(conn, session_id: int, type_: str, payload: dict, now: datetime) -> int:
    return conn.execute(
        "INSERT INTO session_events (event_id, session_id, type, at, payload) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (str(uuid.uuid4()), session_id, type_, now, Jsonb(payload)),
    ).fetchone()["id"]


def consume(conn, session_id: int, marker_id: int, decision: str, generation: int,
            now: datetime) -> dict:
    """Remove the session's one open approval marker for this decision: `{request_id,
    decision}`, `NotOpen`, or `BadAnswer` when the marker does not offer the decision.

    The decision is checked against the stored marker; then one statement removes it only while
    the session is `needs_input` in that generation with that marker as its only one, so a double
    tap, a press losing to the panel and a stale button all fail its WHERE. The session is
    `running` after any decision: the agent goes on with its turn."""
    marker = _open_marker(conn, session_id, marker_id)
    if marker.kind != "permission":
        raise NotOpen(NOT_OPEN)
    if decision not in _decisions(marker):
        raise BadAnswer(NOT_OFFERED)
    _take(conn, session_id, marker, marker_id, generation, {"decision": decision}, now)
    return {"request_id": marker.request_id, "decision": decision}


def consume_form(conn, session_id: int, marker_id: int, picks: list[tuple[list[int], str | None]],
                 generation: int, now: datetime) -> dict:
    """Remove the session's one open question marker for a whole answer, one `(picks, other)` per
    question: `{request_id, answers: {<question>: <label, several joined with ", ", or the other
    text>}}`, `NotOpen` as `consume`, or `BadAnswer` when the answer does not fit the questions.
    The free text goes into the returned answer only, never into the recorded event."""
    marker = _open_marker(conn, session_id, marker_id)
    if form_of(marker) is None:
        raise NotOpen(NOT_OPEN)
    given = _answer_texts(marker.questions, picks)
    _take(conn, session_id, marker, marker_id, generation,
          {"form": True, "picks": [sorted(p) for p, _ in picks],
           "other": [bool(o) for _, o in picks]}, now)
    return {"request_id": marker.request_id, "answers": given}


def _answer_texts(questions: tuple[states.Question, ...],
                  picks: list[tuple[list[int], str | None]]) -> dict[str, str]:
    """The answer of each question as text, in the question's option order, the other text last."""
    if len(picks) != len(questions):
        raise BadAnswer(DOES_NOT_FIT)
    given = {}
    for question, (chosen, other) in zip(questions, picks, strict=True):
        count = len(chosen) + (other is not None)
        if (len(set(chosen)) != len(chosen) or any(p >= len(question.options) for p in chosen)
                or count < 1 or (count > 1 and not question.multi)):
            raise BadAnswer(DOES_NOT_FIT)
        texts = [question.options[p] for p in sorted(chosen)]
        given[question.text] = ", ".join(texts + ([other] if other is not None else []))
    return given


def _open_marker(conn, session_id: int, marker_id: int) -> states.Marker:
    """The one open marker of a platform session, which must be `marker_id` and wait on an
    adapter request; else `NotOpen`."""
    row = conn.execute(
        "SELECT origin, state, markers FROM sessions WHERE id = %s", (session_id,)
    ).fetchone()
    if row is None:
        raise NotOpen(NOT_OPEN)
    if row["origin"] == "external":
        raise NotOpen(IN_TERMINAL)
    markers = states.markers_from_rows(row["markers"])
    if (row["state"] != "needs_input" or len(markers) != 1 or markers[0].id != marker_id
            or markers[0].request_id is None):
        raise NotOpen(NOT_OPEN)
    return markers[0]


def _take(conn, session_id: int, marker: states.Marker, marker_id: int, generation: int,
          answer: dict, now: datetime) -> None:
    """The one statement that removes the marker, only while the session is `needs_input` in
    that generation with that marker as its only one; records `core.answered`."""
    done = conn.execute(
        "UPDATE sessions "
        "   SET markers = '[]'::jsonb, state = 'running', needs_input_kind = NULL, "
        "       last_activity_at = %(now)s "
        " WHERE id = %(sid)s AND state = 'needs_input' AND generation = %(gen)s "
        "   AND jsonb_array_length(markers) = 1 "
        "   AND markers -> 0 ->> 'id' = %(mid)s AND markers -> 0 ->> 'kind' = %(kind)s "
        "RETURNING id, marker_seq",
        {
            "now": now, "sid": session_id, "gen": generation, "mid": str(marker_id),
            "kind": marker.kind,
        },
    ).fetchone()
    if done is None:
        raise NotOpen(NOT_OPEN)
    _record(conn, session_id, "core.answered", {
        "generation": generation, "marker_id": marker_id, **answer,
        "marker": states.markers_to_rows([marker])[0], "marker_seq": done["marker_seq"],
    }, now)


def reopen(conn, session_id: int, marker_id: int, generation: int, now: datetime) -> bool:
    """Put back the marker an answer consumed when it was never delivered; False when the
    session has moved on since (any newer event, a newer marker, another state)."""
    # the lock `events.ingest` holds while it records and applies an event: one in flight has
    # committed before the reads below
    locked = conn.execute(
        "SELECT id FROM sessions WHERE id = %s FOR UPDATE", (session_id,)
    ).fetchone()
    if locked is None:
        return False
    answered = conn.execute(
        "SELECT id, payload FROM session_events "
        "WHERE session_id = %s AND type = 'core.answered' "
        "AND payload ->> 'marker_id' = %s AND payload ->> 'generation' = %s "
        "ORDER BY id DESC LIMIT 1",
        (session_id, str(marker_id), str(generation)),
    ).fetchone()
    if answered is None:
        return False
    payload = answered["payload"]
    marker = payload["marker"]
    restored = conn.execute(
        "UPDATE sessions SET markers = jsonb_build_array(%(marker)s), state = 'needs_input', "
        "       needs_input_kind = %(kind)s "
        " WHERE id = %(sid)s AND generation = %(gen)s AND state = 'running' "
        "   AND markers = '[]'::jsonb AND marker_seq = %(seq_at_consume)s "
        "   AND NOT EXISTS (SELECT 1 FROM session_events "
        "                    WHERE session_id = %(sid)s AND id > %(answered_event_id)s) "
        "RETURNING id",
        {
            "marker": Jsonb(marker), "kind": marker["kind"], "sid": session_id,
            "gen": generation, "seq_at_consume": payload["marker_seq"],
            "answered_event_id": answered["id"],
        },
    ).fetchone()
    if restored is None:
        return False
    _record(conn, session_id, "core.reopened",
            {"generation": generation, "marker_id": marker_id}, now)
    return True


# --- Telegram lookups -----------------------------------------------------------------------


def record_prompt(
    conn, chat_id: int, telegram_message_id: int, session_id: int, marker_id: int
) -> None:
    """Map an "Other..." force-reply prompt to the question it asks text for. Telegram message
    ids are per chat, so the chat is part of the key."""
    conn.execute(
        # no conflict target: until a live database's key has moved to (chat_id,
        # telegram_message_id) the key is the message id alone
        "INSERT INTO telegram_prompts (chat_id, telegram_message_id, session_id, marker_id) "
        "VALUES (%s, %s, %s, %s) ON CONFLICT DO NOTHING",
        (chat_id, telegram_message_id, session_id, marker_id),
    )


def reply_target(conn, chat_id: int, telegram_message_id: int) -> dict | None:
    """The session behind a replied-to Telegram message in a chat, or None."""
    prompt = conn.execute(
        "SELECT session_id, marker_id FROM telegram_prompts "
        "WHERE chat_id = %s AND telegram_message_id = %s",
        (chat_id, telegram_message_id),
    ).fetchone()
    if prompt is not None:
        session_id, other_prompt = prompt["session_id"], {"marker_id": prompt["marker_id"]}
    else:
        sent = conn.execute(
            "SELECT n.session_id FROM notification_deliveries d "
            "JOIN notifications n ON n.id = d.notification_id "
            "WHERE d.chat_id = %s AND d.telegram_message_id = %s AND n.session_id IS NOT NULL "
            "ORDER BY n.id DESC LIMIT 1",
            (chat_id, telegram_message_id),
        ).fetchone()
        if sent is None:
            return None
        session_id, other_prompt = sent["session_id"], None
    return session_target(conn, session_id, other_prompt)


def session_target(conn, session_id: int, other_prompt: dict | None) -> dict:
    """What a reply to a session needs to know: its origin, state and open questions."""
    row = conn.execute(
        "SELECT origin, state, needs_input_kind, jsonb_array_length(markers) AS open_markers "
        "FROM sessions WHERE id = %s",
        (session_id,),
    ).fetchone()
    return {"session_id": session_id, **row, "other_prompt": other_prompt}


# --- routes ---------------------------------------------------------------------------------


def _int(body: dict, key: str, maximum: int = 2**31 - 1) -> int:
    value = body.get(key)
    if not isinstance(value, int) or isinstance(value, bool) or not 0 <= value <= maximum:
        raise http.HttpError(400, f"{key} must be an integer")
    return value


def _whole_answer(value) -> list[tuple[list[int], str | None]]:
    """`answers` off the wire: one `{picks: [int], other: str | null}` per question; the free
    text trimmed, then one line of printable characters; blank text is none."""
    if not isinstance(value, list) or not 1 <= len(value) <= MAX_QUESTIONS:
        raise http.HttpError(400, "answers must be a list of 1 to 4 answers")
    out = []
    for item in value:
        if not isinstance(item, dict) or set(item) - {"picks", "other"}:
            raise http.HttpError(400, "an answer is {picks, other}")
        picks, other = item.get("picks", []), item.get("other")
        if not isinstance(picks, list) or not all(
                isinstance(p, int) and not isinstance(p, bool) and 0 <= p < 64 for p in picks):
            raise http.HttpError(400, "picks must be option indexes")
        if other is not None:
            if not isinstance(other, str):
                raise http.HttpError(400, "other must be one line of text")
            other = other.strip() or None  # nothing left means no free text
        if other is not None and (
                len(other) > OTHER_MAX_CHARS
                or any(unicodedata.category(ch) == "Cc" for ch in other)):
            raise http.HttpError(400, "other must be one line of text")
        out.append((picks, other))
    return out


def _session_exists(conn, session_id: int) -> None:
    if conn.execute("SELECT 1 FROM sessions WHERE id = %s", (session_id,)).fetchone() is None:
        raise http.HttpError(404, "not found")


def _answer_route(ctx):
    session_id = http.path_id(ctx.params["id"])
    http.refuse_nul(ctx.body)
    marker_id = _int(ctx.body, "marker_id")
    generation = _int(ctx.body, "generation")
    if ("decision" in ctx.body) == ("answers" in ctx.body):
        raise http.HttpError(400, "send a decision or answers")
    if "answers" in ctx.body:
        picks = _whole_answer(ctx.body.get("answers"))
        _session_exists(ctx.conn, session_id)
        try:
            return 200, consume_form(ctx.conn, session_id, marker_id, picks, generation, ctx.now)
        except NotOpen as err:
            raise http.HttpError(409, str(err)) from None
        except BadAnswer as err:
            raise http.HttpError(400, str(err)) from None
    decision = ctx.body.get("decision")
    if not isinstance(decision, str) or not decision:
        raise http.HttpError(400, "decision must be a string")
    _session_exists(ctx.conn, session_id)
    try:
        return 200, consume(ctx.conn, session_id, marker_id, decision, generation, ctx.now)
    except NotOpen as err:
        raise http.HttpError(409, str(err)) from None
    except BadAnswer as err:
        raise http.HttpError(400, str(err)) from None


def _reopen_route(ctx):
    session_id = http.path_id(ctx.params["id"])
    marker_id = http.path_id(ctx.params["marker_id"])
    generation = _int(ctx.body, "generation")
    _session_exists(ctx.conn, session_id)
    return 200, {"reopened": reopen(ctx.conn, session_id, marker_id, generation, ctx.now)}


def _message_route(ctx):
    chat_id, message_id = int(ctx.params["chat_id"]), int(ctx.params["message_id"])
    if message_id > _BIGINT_MAX or not -_BIGINT_MAX - 1 <= chat_id <= _BIGINT_MAX:
        raise http.HttpError(404, "not found")
    target = reply_target(ctx.conn, chat_id, message_id)
    if target is None:
        raise http.HttpError(404, "not found")
    return 200, target


def _prompt_route(ctx):
    chat_id = telegram_bot.chat_id_of(ctx.body.get("chat_id"), "chat_id")
    message_id = _int(ctx.body, "telegram_message_id", _BIGINT_MAX)
    session_id = _int(ctx.body, "session_id")
    marker_id = _int(ctx.body, "marker_id")
    _session_exists(ctx.conn, session_id)
    record_prompt(ctx.conn, chat_id, message_id, session_id, marker_id)
    return 201, {}


_MESSAGE = r"/api/telegram/messages/(?P<chat_id>-?\d{1,19})/(?P<message_id>\d+)"

ROUTES = [
    http.Route("POST", re.compile(r"/api/sessions/(?P<id>\d+)/answers"), "owner", _answer_route),
    http.Route("POST", re.compile(r"/api/sessions/(?P<id>\d+)/answers/(?P<marker_id>\d+)/reopen"),
               "owner", _reopen_route),
    http.Route("GET", re.compile(_MESSAGE), "owner", _message_route),
    http.Route("POST", re.compile(r"/api/telegram/prompts"), "owner", _prompt_route),
]
