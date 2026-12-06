"""The internal listener: reachable from the Docker network only, never mounted on the public app.

Four routes with the Telegram bearer: `POST /internal/sessions/<id>/prompt`, `/decide` and
`/interrupt` (answers `{reason}` bodies telegram branches on; 400 with the agent's own reason
when it did not take the frame; 502 when the core lookup fails, nothing sent) and
`GET /internal/machines/<id>/history`. Request bodies are never logged, and read up to
`MAX_BODY_BYTES`.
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
    "stale": 409,
    "busy": 409,
    "offline": 503,
    "not_platform": 404,
    # The agent did not take the frame; the answer carries its own reason.
    **{reason: 400 for reason in relay.REJECTIONS},
}

# The most a request body may be: a prompt within MAX_TEXT_BYTES whose JSON escapes fit
# MAX_FRAME_CHARS (up to 12 characters for one 4-octet character), and room for the keys.
MAX_BODY_BYTES = 1024 * 1024

_BODY_KEYS = {"prompt": {"text"}, "decide": {"request_id", "decision", "answers"}}


def _reason(status: int, reason: str) -> JSONResponse:
    return JSONResponse({"reason": reason}, status_code=status)


def _authorized(request: Request) -> bool:
    expected = config.TELEGRAM_TOKEN
    header = request.headers.get("authorization", "")
    if not expected or not header.startswith("Bearer "):
        return False
    # Bytes, so a non-ASCII header compares False instead of raising.
    return hmac.compare_digest(header[len("Bearer "):].encode(), expected.encode())


async def _read_body(request) -> bytes | None:
    """The request body, or None when it passes MAX_BODY_BYTES: refused on its Content-Length
    before a read, and cut at the cap while streamed, whatever the header says."""
    declared = request.headers.get("content-length")
    if declared is not None and (not (declared.isascii() and declared.isdigit())
                                 or int(declared) > MAX_BODY_BYTES):
        return None
    body = bytearray()
    async for chunk in request.stream():
        body += chunk
        if len(body) > MAX_BODY_BYTES:
            return None
    return bytes(body)


async def _fields(kind: str, request: Request) -> dict | None:
    """The frame fields of a `prompt` (`{text}`) or a `decide` (`{request_id, decision |
    answers}`), each value bounded as for a browser; None for any other body. An `interrupt`
    takes no body, and none is read."""
    if kind == "interrupt":
        return {}
    raw = await _read_body(request)
    if raw is None:
        return None
    try:
        body = json.loads(raw)
    except ValueError:
        return None
    if not isinstance(body, dict) or not set(body) <= _BODY_KEYS[kind]:
        return None
    return relay.action_fields(kind, body)[0]


async def _session_action(kind: str, session_id: str, request: Request):
    started = time.monotonic()
    if not _authorized(request):
        return _reason(401, "unauthorized")
    wanted = await _fields(kind, request)
    if wanted is None:
        return _reason(400, "bad_request")
    if not relay.is_session_id(session_id):
        return _reason(404, "not_platform")

    try:
        status, found = await run_in_threadpool(upstream.call, "GET", f"/api/sessions/{session_id}")
    except upstream.UpstreamDown:
        return _reason(502, "core_unreachable")
    except upstream.UpstreamMisconfigured:
        return _reason(502, "panel_misconfigured")
    if status == 404:
        return _reason(404, "not_platform")
    session = found.get("session") if isinstance(found, dict) else None
    if status != 200 or not isinstance(session, dict) or type(session.get("machine_id")) is not int:
        return _reason(502, "core_unreachable")
    if session.get("origin") != "platform":
        return _reason(404, "not_platform")

    left = ROUTE_DEADLINE_SECONDS - (time.monotonic() - started)
    outcome = await relay.route_frame(session_id, session["machine_id"], kind, wanted,
                                      timeout=min(ACK_TIMEOUT_SECONDS, left))
    if outcome == "sent":
        return JSONResponse({"sent": True})
    return _reason(_STATUS[outcome], outcome)


@internal_app.post("/internal/sessions/{session_id}/prompt")
async def session_prompt(session_id: str, request: Request):
    return await _session_action("prompt", session_id, request)


@internal_app.post("/internal/sessions/{session_id}/decide")
async def session_decide(session_id: str, request: Request):
    return await _session_action("decide", session_id, request)


@internal_app.post("/internal/sessions/{session_id}/interrupt")
async def session_interrupt(session_id: str, request: Request):
    return await _session_action("interrupt", session_id, request)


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
