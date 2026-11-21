"""The internal listener: reachable from the Docker network only, never routed
publicly, never mounted on the public app.

Two routes, both with the Telegram bearer. Telegram's way to type into a
session: `POST /internal/sessions/<id>/input`. It answers `{reason}` bodies,
which telegram branches on: the relay's outcomes, 401/400, and 502
`core_unreachable` / `panel_misconfigured` when the session lookup in core fails
(nothing was typed). Request bodies are never logged.

And a machine's past conversations: `GET /internal/machines/<id>/history` ->
200 `{items}`, 503 `{reason: "offline"}`, 504 `{reason: "timeout"}`, 401, and 404
`{reason: "not_found"}` for a non-numeric id.
"""
import hmac
import json
import time

from fastapi import FastAPI, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from wm_panel import config, relay, upstream

# The most the route gives the relay (the send and the agent's ack) after the
# session lookup.
ACK_TIMEOUT_SECONDS = 10.0
# The whole route answers within this, below `PanelInput`'s 15 s, so Telegram
# always hears the panel's own answer: a slow core lookup (2 s connect + 5 s read
# at most) leaves the relay only what remains.
ROUTE_DEADLINE_SECONDS = 13.0

internal_app = FastAPI(debug=False, docs_url=None, redoc_url=None, openapi_url=None)

_STATUS = {
    "sent": 200,
    "panel_typing": 409,
    "dialog_open": 409,
    "dialog_changed": 409,
    "offline": 503,
    "not_typable": 404,
}


def _reason(status: int, reason: str) -> JSONResponse:
    return JSONResponse({"reason": reason}, status_code=status)


def _authorized(request: Request) -> bool:
    expected = config.TELEGRAM_TOKEN
    header = request.headers.get("authorization", "")
    if not expected or not header.startswith("Bearer "):
        return False
    # Bytes, so a non-ASCII header compares False instead of raising.
    return hmac.compare_digest(header[len("Bearer "):].encode(), expected.encode())


def _input(body) -> dict | None:
    """`{text}` or `{keys[, expect | enter]}`, each value bounded; None otherwise."""
    if not isinstance(body, dict):
        return None
    if ("text" in body) == ("keys" in body):
        return None
    name = "text" if "text" in body else "keys"
    allowed = {"text"} if name == "text" else {"keys", "expect", "enter"}
    if not set(body) <= allowed or ("expect" in body and "enter" in body):
        return None
    value = body[name]
    if not isinstance(value, str) or not value or len(value) > relay.MAX_KEYS_CHARS:
        return None
    expect = body.get("expect")
    if expect is not None and (not isinstance(expect, str)
                               or len(expect) > relay.MAX_EXPECT_CHARS):
        return None
    enter = body.get("enter", False)
    if not isinstance(enter, bool):
        return None
    return {name: value, "expect": expect, "enter": enter}


@internal_app.post("/internal/sessions/{session_id}/input")
async def session_input(session_id: str, request: Request):
    started = time.monotonic()
    if not _authorized(request):
        return _reason(401, "unauthorized")
    try:
        body = json.loads(await request.body())
    except ValueError:
        return _reason(400, "bad_request")
    wanted = _input(body)
    if wanted is None:
        return _reason(400, "bad_request")
    if not relay.is_session_id(session_id):
        return _reason(404, "not_typable")

    try:
        status, found = await run_in_threadpool(upstream.call, "GET", f"/api/sessions/{session_id}")
    except upstream.UpstreamDown:
        return _reason(502, "core_unreachable")
    except upstream.UpstreamMisconfigured:
        return _reason(502, "panel_misconfigured")
    if status == 404:
        return _reason(404, "not_typable")
    session = found.get("session") if isinstance(found, dict) else None
    if status != 200 or not isinstance(session, dict) or type(session.get("machine_id")) is not int:
        return _reason(502, "core_unreachable")
    if session.get("origin") == "external" or not session.get("tmux_name"):
        return _reason(404, "not_typable")

    left = ROUTE_DEADLINE_SECONDS - (time.monotonic() - started)
    outcome = await relay.route_input(session_id, session["machine_id"],
                                      timeout=min(ACK_TIMEOUT_SECONDS, left), **wanted)
    if outcome == "sent":
        return JSONResponse({"sent": True})
    return _reason(_STATUS[outcome], outcome)


@internal_app.get("/internal/machines/{machine_id}/history")
async def machine_history(machine_id: str, request: Request):
    if not _authorized(request):
        return _reason(401, "unauthorized")
    if not (machine_id.isascii() and machine_id.isdigit()):
        return _reason(404, "not_found")
    try:
        items = await relay.request_history(int(machine_id),
                                            timeout=relay.HISTORY_TIMEOUT_SECONDS)
    except relay.HistoryUnavailable as unavailable:
        if unavailable.reason == "timeout":
            return _reason(504, "timeout")
        return _reason(503, "offline")
    return JSONResponse({"items": items})
