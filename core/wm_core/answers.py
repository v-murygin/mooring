"""Answer buttons: what a needs-input session offers, the compare-and-set that consumes its one
open marker, the reopen after an undelivered answer, and the Telegram reply lookup.

A button is offered and accepted only while exactly one marker is open: the TUI shows one dialog
at a time. Lock order: the `sessions` row, then the `session_events` row. Never imports `notify`.
"""

from __future__ import annotations

import re
import unicodedata
import uuid
from datetime import datetime

from psycopg.types.json import Jsonb

from . import dialog_keys, http, states, telegram_bot

NOT_OPEN = "This question is no longer open"
IN_TERMINAL = "Answer in the terminal"
IN_PANEL = "Answer in the panel"
CALLBACK_MAX_BYTES = 64
# AskUserQuestion's own limit on the questions of one dialog.
MAX_QUESTIONS = 4
# The free text of one question; four of them stay well inside the panel relay's key frame.
OTHER_MAX_CHARS = 1000
ANSWER_LABEL = "Answer"

_BIGINT_MAX = 2**63 - 1


class NotOpen(Exception):
    """The marker is gone, the session moved on, or the choice does not answer this dialog."""


def _choice_kind(choice: str, marker: states.Marker) -> str:
    """The marker kind a choice belongs to: permission choices answer only a permission."""
    return "permission" if choice in dialog_keys.PERMISSION_CHOICES else marker.kind


def _choices(marker: states.Marker) -> list[str]:
    if marker.kind == "question":
        return [str(i) for i in range(len(marker.options))] + [dialog_keys.OTHER]
    if marker.kind == "elicitation":
        return [str(i) for i in range(len(marker.options))]
    return []


def _buttons(marker: states.Marker) -> list[dict]:
    """The marker's buttons; [] when the platform does not map its dialog. A question with an
    option the keys cannot reach maps as a whole to nothing."""
    if marker.multi:
        return []
    if marker.kind == "permission":
        labels = dialog_keys.permission_labels(marker.tool_name) or {}
        return [{"choice": c, "label": label} for c, label in labels.items()]
    if marker.kind == "elicitation" and marker.tool_name not in ("enum", "boolean"):
        return []
    found = []
    for choice in _choices(marker):
        label = dialog_keys.label_for(marker.kind, marker.tool_name, choice, marker.options)
        if label is not None:
            found.append({"choice": choice, "label": label})
        elif marker.kind == "question" and choice != dialog_keys.OTHER:
            return []
    return found


def form_of(marker: states.Marker) -> list[dict] | None:
    """The questions of an AskUserQuestion dialog the buttons cannot answer in one press (more
    than one question, or a multi-select one) and a whole answer can: `[{text, options,
    multi}]`, else None."""
    if marker.kind != "question" or not marker.multi:
        return None
    if not 1 <= len(marker.questions) <= MAX_QUESTIONS or any(
            dialog_keys.free_text_keys(q.options) is None for q in marker.questions):
        return None
    return [{"text": q.text, "options": list(q.options), "multi": q.multi}
            for q in marker.questions]


def _offer(origin: str, state: str, markers: tuple[states.Marker, ...]) -> dict:
    if origin == "external":
        # its keys cannot be typed: a press would consume the marker and leave the dialog open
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
    """`{buttons: [{choice, label}], reason}` for a session row (`origin`, `state`, `markers`),
    with `questions` for a dialog answered as a whole (`form_of`)."""
    return _offer(session["origin"], session["state"], states.markers_from_rows(session["markers"]))


def callbacks_for(session_id: int, marker: states.Marker) -> list[dict]:
    """Telegram inline buttons for `marker`: `[{text, data: "ans:<session>:<marker>:<choice>"}]`,
    a permission's allow with `style` `success` and its deny with `danger`. The labels are the
    dialog's own. A dialog answered as a whole gets one Answer button, `aq:<session>:<marker>:go`,
    that opens the bot's step-by-step answer."""
    if form_of(marker) is not None:
        return [{"text": ANSWER_LABEL, "data": f"aq:{session_id}:{marker.id}:go",
                 "style": "primary"}]
    found = []
    for button in _buttons(marker):
        data = f"ans:{session_id}:{marker.id}:{button['choice']}"
        assert len(data.encode()) < CALLBACK_MAX_BYTES, "callback_data over Telegram's 64 bytes"
        callback = {"text": button["label"], "data": data}
        if button["choice"] in _STYLES:
            callback["style"] = _STYLES[button["choice"]]
        found.append(callback)
    return found


# The go-ahead in green, the refusal in red (Bot API `InlineKeyboardButton.style`).
_STYLES = {"allow": "success", "deny": "danger"}


# --- consume and reopen ---------------------------------------------------------------------


def _record(conn, session_id: int, type_: str, payload: dict, now: datetime) -> int:
    return conn.execute(
        "INSERT INTO session_events (event_id, session_id, type, at, payload) "
        "VALUES (%s, %s, %s, %s, %s) RETURNING id",
        (str(uuid.uuid4()), session_id, type_, now, Jsonb(payload)),
    ).fetchone()["id"]


def consume(conn, session_id: int, marker_id: int, choice: str, generation: int,
            now: datetime) -> dict:
    """Remove the session's one open marker for this answer: `{keys, expect}`, or `NotOpen`.

    The keys come from the stored marker; then one statement removes it only while the session
    is `needs_input` in that generation with that marker as its only one, so a double tap, a
    press losing to the panel and a stale button all fail its WHERE. A deny leaves the session
    `idle` (No and Esc fire no hook; Claude then waits for a prompt), any other answer
    `running`."""
    marker = _open_marker(conn, session_id, lambda o: o["buttons"])
    keys = dialog_keys.keys_for(marker.kind, marker.tool_name, choice, marker.options)
    if keys is None:
        raise NotOpen(NOT_OPEN)
    expect = dialog_keys.expect_for(marker.kind, marker.tool_name, choice, marker.options)
    _take(conn, session_id, marker, marker_id, generation, _choice_kind(choice, marker),
          "idle" if choice == "deny" else "running", {"choice": choice}, now)
    return {"keys": keys, "expect": expect}


class BadAnswer(Exception):
    """A whole answer that does not fit its dialog's questions."""


def consume_form(conn, session_id: int, marker_id: int, picks: list[tuple[list[int], str | None]],
                 generation: int, now: datetime) -> dict:
    """Remove the session's one open AskUserQuestion marker for a whole answer, one `(picks,
    other)` per question: `{keys, expect}`, `NotOpen` as `consume`, or `BadAnswer` when the
    answer does not fit the questions. The free text goes into the keys only, never into the
    recorded event."""
    marker = _open_marker(conn, session_id, lambda o: o.get("questions"))
    if marker.id != marker_id:
        raise NotOpen(NOT_OPEN)
    keys = dialog_keys.form_keys([(q.options, q.multi) for q in marker.questions], picks)
    if keys is None:
        raise BadAnswer("the answer does not fit the questions")
    _take(conn, session_id, marker, marker_id, generation, marker.kind, "running",
          {"choice": "form", "picks": [sorted(p) for p, _ in picks],
           "other": [bool(o) for _, o in picks]}, now)
    return {"keys": keys, "expect": dialog_keys.form_expect([q.text for q in marker.questions])}


def _open_marker(conn, session_id: int, offered) -> states.Marker:
    """The session's one open marker when `offered(offer)` holds, else `NotOpen`."""
    row = conn.execute(
        "SELECT origin, state, markers FROM sessions WHERE id = %s", (session_id,)
    ).fetchone()
    if row is None or not offered(offer(row)):
        raise NotOpen(NOT_OPEN)
    # `_take` checks the marker id against the row it locks
    (marker,) = states.markers_from_rows(row["markers"])
    return marker


def _take(conn, session_id: int, marker: states.Marker, marker_id: int, generation: int,
          kind: str, state: str, answer: dict, now: datetime) -> None:
    """The one statement that removes the marker, only while the session is `needs_input` in
    that generation with that marker as its only one; records `core.answered`."""
    done = conn.execute(
        "UPDATE sessions "
        "   SET markers = '[]'::jsonb, state = %(state)s, needs_input_kind = NULL, "
        "       last_activity_at = %(now)s "
        " WHERE id = %(sid)s AND state = 'needs_input' AND generation = %(gen)s "
        "   AND jsonb_array_length(markers) = 1 "
        "   AND markers -> 0 ->> 'id' = %(mid)s AND markers -> 0 ->> 'kind' = %(kind)s "
        "RETURNING id, marker_seq",
        {
            "state": state, "now": now, "sid": session_id,
            "gen": generation, "mid": str(marker_id), "kind": kind,
        },
    ).fetchone()
    if done is None:
        raise NotOpen(NOT_OPEN)
    _record(conn, session_id, "core.answered", {
        "generation": generation, "marker_id": marker_id, **answer,
        "marker": states.markers_to_rows([marker])[0], "marker_seq": done["marker_seq"],
    }, now)


def reopen(conn, session_id: int, marker_id: int, generation: int, now: datetime) -> bool:
    """Put back the marker an answer consumed when its keys were never delivered; False when
    the session has moved on since (any newer event, a newer marker, another state)."""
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
        " WHERE id = %(sid)s AND generation = %(gen)s AND state = %(state_at_consume)s "
        "   AND markers = '[]'::jsonb AND marker_seq = %(seq_at_consume)s "
        "   AND NOT EXISTS (SELECT 1 FROM session_events "
        "                    WHERE session_id = %(sid)s AND id > %(answered_event_id)s) "
        "RETURNING id",
        {
            "marker": Jsonb(marker), "kind": marker["kind"], "sid": session_id,
            "gen": generation,
            "state_at_consume": "idle" if payload["choice"] == "deny" else "running",
            "seq_at_consume": payload["marker_seq"], "answered_event_id": answered["id"],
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
    text one line of printable characters."""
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
        if other is not None and (
                not isinstance(other, str) or not other.strip()
                or len(other) > OTHER_MAX_CHARS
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
    if "answers" in ctx.body:
        picks = _whole_answer(ctx.body.get("answers"))
        _session_exists(ctx.conn, session_id)
        try:
            return 200, consume_form(ctx.conn, session_id, marker_id, picks, generation, ctx.now)
        except NotOpen:
            raise http.HttpError(409, NOT_OPEN) from None
        except BadAnswer as err:
            raise http.HttpError(400, str(err)) from None
    choice = ctx.body.get("choice")
    if not isinstance(choice, str) or not choice:
        raise http.HttpError(400, "choice must be a string")
    if choice == dialog_keys.OTHER:
        text = ctx.body.get("text")
        if not isinstance(text, str) or not text.strip():
            raise http.HttpError(400, "text is required for other")
    _session_exists(ctx.conn, session_id)
    try:
        return 200, consume(ctx.conn, session_id, marker_id, choice, generation, ctx.now)
    except NotOpen:
        raise http.HttpError(409, NOT_OPEN) from None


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
