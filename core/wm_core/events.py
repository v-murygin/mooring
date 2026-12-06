"""`POST /api/machine/events`: hook and agent events already attributed to this machine's sessions.

Each item runs in its own savepoint. Only a bad item is `rejected` (malformed, another machine's
session, unreadable fields, a `DataError`), because the agent never resends one; any other
database error fails the whole request so the agent resends and `event_id` dedupes it.
Unreadable fields log at WARNING, so a mapping bug is never silent. A `wm.report` event keeps only
its `status`; the body lives on the session row. Free text (messages, questions, ask text, the
report and meta values) passes through `redact` before anything is stored or sent.
"""

import json
import logging
import re
import uuid
from datetime import UTC, datetime

import psycopg
from psycopg.types.json import Jsonb

from . import handoff, http, live, redact, sessions, states

log = logging.getLogger("wm-core")

BATCH_MAX = 100
REPORT_MAX_BYTES = 65536
REPORT_CUT_MARK = "\n[cut at 64 KB]"
ATTACHMENT_MAX_BYTES = 65536
META_MAX_KEYS = 32
META_VALUE_MAX_CHARS = 500

_ID_MAX = 2**31 - 1
# What the state mapping raises on fields of an unexpected shape: the item is malformed.
_UNREADABLE = (TypeError, ValueError, AttributeError, KeyError, IndexError)


class _Rejected(Exception):
    """A bad item; the message is a fixed reason, never a field value."""


class _Unreadable(_Rejected):
    """Fields the state mapping could not read."""


_TYPE_SHOWN = re.compile(r"[A-Za-z][A-Za-z0-9_.]{0,63}")


def _shown_type(type_: str) -> str:
    """An event type safe for a log line: a hook name or `wm.*` name as is, else a mark."""
    return type_ if _TYPE_SHOWN.fullmatch(type_) else "(unnamed type)"


def _stored_fields(type_: str, fields: dict) -> dict:
    if type_ == "wm.report":
        status = fields.get("status")
        return {"status": status if isinstance(status, str) else None}
    return fields


def _redacted(fields: dict) -> dict:
    """A copy with the free text redacted: `message`, `text`, `summary` and each question's
    `question`. Option labels, elicitation values, call keys, agent ids and paths stay byte-exact:
    an answer matches the labels on the screen and the keys pair the hooks of one call."""
    clean = dict(fields)
    for key in ("message", "text", "summary"):
        if key in fields:
            clean[key] = redact.text(fields[key])
    questions = fields.get("questions")
    if isinstance(questions, list):
        clean["questions"] = [
            {**q, "question": redact.text(q["question"])}
            if isinstance(q, dict) and "question" in q else q
            for q in questions
        ]
    return clean


def _session_id(value) -> int | None:
    if isinstance(value, int) and not isinstance(value, bool) and 0 < value <= _ID_MAX:
        return value
    return None


def _parse(item) -> tuple[str, int, int, str, datetime, dict, str | None]:
    if not isinstance(item, dict):
        raise _Rejected("not an object")
    try:
        event_id = str(uuid.UUID(item.get("event_id")))
    except (TypeError, ValueError, AttributeError):
        raise _Rejected("event_id is not a UUID") from None
    session_id = _session_id(item.get("session_id"))
    if session_id is None:
        raise _Rejected("session_id is not a session id")
    generation = item.get("generation")
    if not isinstance(generation, int) or isinstance(generation, bool):
        raise _Rejected("generation is not an integer")
    type_ = item.get("type")
    if not isinstance(type_, str) or not type_:
        raise _Rejected("type is not a string")
    try:
        at = datetime.fromisoformat(item.get("at"))
    except (TypeError, ValueError):
        raise _Rejected("at is not an ISO time") from None
    if at.tzinfo is None:
        at = at.replace(tzinfo=UTC)
    fields = item.get("fields")
    if not isinstance(fields, dict):
        raise _Rejected("fields is not an object")
    agent_session_id = item.get("agent_session_id")
    if agent_session_id is not None and not isinstance(agent_session_id, str):
        raise _Rejected("agent_session_id is not a string")
    return event_id, session_id, generation, type_, at, fields, agent_session_id


def _cut_report(summary) -> str | None:
    if not isinstance(summary, str):
        return None
    raw = summary.encode()
    if len(raw) <= REPORT_MAX_BYTES:
        return summary
    return raw[:REPORT_MAX_BYTES].decode(errors="ignore") + REPORT_CUT_MARK


def _bounded_attachment(attachment):
    size = len(json.dumps(attachment, ensure_ascii=False).encode())
    if size <= ATTACHMENT_MAX_BYTES:
        return attachment
    name = attachment.get("name") if isinstance(attachment, dict) else None
    return {"name": name, "dropped": "over 64 KB"}


def _store_report(conn, row: dict, event_row_id: int, generation: int, fields: dict) -> None:
    """One report per generation: the first `wm.report` of the session's current generation is
    stored, on an ended session too. A late report of an older generation is recorded only, so
    it never replaces the newer generation's. `fields` is already redacted (`_redacted`); the
    attachments are redacted here."""
    if generation != row["generation"]:
        return
    earlier = conn.execute(
        "SELECT 1 FROM session_events WHERE session_id = %s AND type = 'wm.report' "
        "AND payload->>'generation' = %s AND id <> %s LIMIT 1",
        (row["id"], str(generation), event_row_id),
    ).fetchone()
    if earlier is not None:
        return
    status = fields.get("status")
    attachments = fields.get("attachments")
    conn.execute(
        "UPDATE sessions SET report = %s, report_status = %s, report_attachments = %s "
        "WHERE id = %s",
        (
            _cut_report(fields.get("summary")),
            status if isinstance(status, str) else None,
            Jsonb([_bounded_attachment(redact.tree(a)) for a in attachments])
            if isinstance(attachments, list) else None,
            row["id"],
        ),
    )


def _merge_meta(conn, row: dict, fields: dict) -> None:
    """String keys and values only; a value is cut to META_VALUE_MAX_CHARS; a key that would
    take the row past META_MAX_KEYS is dropped, while an existing key is always updated. A key
    that names a secret (`GITHUB_TOKEN`) keeps only the mark as its value."""
    incoming = fields.get("meta")
    if not isinstance(incoming, dict):
        return
    merged = dict(row["meta"] or {})
    for key, value in incoming.items():
        if not isinstance(key, str) or not isinstance(value, str):
            continue
        if key in merged or len(merged) < META_MAX_KEYS:
            merged[key] = (redact.MARK if redact.names_a_secret(key)
                           else redact.text(value)[:META_VALUE_MAX_CHARS])
    conn.execute("UPDATE sessions SET meta = %s WHERE id = %s", (Jsonb(merged), row["id"]))


def _ingest_one(conn, item, owned: set[int], now: datetime) -> str:
    event_id, session_id, generation, type_, at, fields, agent_session_id = _parse(item)
    if session_id not in owned:
        raise _Rejected("not a session of this machine")
    # A report's row keeps only its status, so its body is redacted after the dedupe.
    stored = _redacted(_stored_fields(type_, fields))
    payload = {"generation": generation, "fields": stored,
               "agent_session_id": agent_session_id}
    inserted = conn.execute(
        "INSERT INTO session_events (event_id, session_id, type, at, payload) "
        "VALUES (%s, %s, %s, %s, %s) ON CONFLICT (event_id) DO NOTHING RETURNING id",
        (event_id, session_id, type_, at, Jsonb(payload)),
    ).fetchone()
    if inserted is None:
        return "duplicates"
    fields = _redacted(fields) if type_ == "wm.report" else stored
    row, view = sessions.load_view(conn, session_id, lock=True)
    event = states.Event(event_id=event_id, type=type_, at=at, generation=generation,
                         fields=fields, agent_session_id=agent_session_id)
    try:
        effect = states.apply_event(view, event)
    except _UNREADABLE as err:
        raise _Unreadable(
            f"{_shown_type(type_)} fields not readable ({type(err).__name__})") from None
    if type_ == "wm.report":
        _store_report(conn, row, inserted["id"], generation, fields)
    elif type_ == "wm.meta":
        _merge_meta(conn, row, fields)
    sessions.apply_effect(conn, session_id, effect, event_id, now)
    if type_ == "agent.turn_ended" and generation == row["generation"]:
        handoff.after_turn(conn, row, now)  # a handoff asked during the turn goes now
    # a reading or a name is no turn step: it must not open a live row
    if type_ not in ("agent.usage", "agent.title"):
        live.after_event(conn, view, effect, event, now)
    return "accepted"


def ingest(conn, machine_id: int, items: list, now: datetime) -> dict:
    """Apply one batch in the caller's transaction; `{accepted, duplicates, rejected}`."""
    counts = {"accepted": 0, "duplicates": 0, "rejected": 0}
    named = sorted({
        sid for sid in (_session_id(i.get("session_id")) for i in items if isinstance(i, dict))
        if sid is not None
    })
    # Every row the batch names, locked up front in id order - the order `reconcile` takes -
    # so a batch naming 9 then 7 and a heartbeat on both can never deadlock. This statement also
    # opens the transaction, so each item's block below is a savepoint inside it.
    owned = {
        r["id"] for r in conn.execute(
            "SELECT id FROM sessions WHERE id = ANY(%s) AND machine_id = %s ORDER BY id "
            "FOR UPDATE",
            (named, machine_id),
        ).fetchall()
    }
    for item in items:
        try:
            with conn.transaction():
                counts[_ingest_one(conn, item, owned, now)] += 1
        except _Rejected as why:
            level = logging.WARNING if isinstance(why, _Unreadable) else logging.INFO
            log.log(level, "event rejected: %s", why)
            counts["rejected"] += 1
        except psycopg.errors.DataError as err:
            log.info("event rejected: %s", type(err).__name__)
            counts["rejected"] += 1
    return counts


def _events_route(ctx):
    items = ctx.body.get("events")
    if not isinstance(items, list):
        raise http.HttpError(400, "events must be a list")
    if len(items) > BATCH_MAX:
        raise http.HttpError(400, f"at most {BATCH_MAX} events per batch")
    return 200, ingest(ctx.conn, ctx.principal.machine_id, items, ctx.now)


ROUTES = [http.Route("POST", re.compile(r"/api/machine/events"), "machine", _events_route)]
