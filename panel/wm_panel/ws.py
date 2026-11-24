"""The two socket routes: each machine's agent in, each browser's session out.

Both are authenticated here, before `relay` sees a frame. The agent socket is
the daemon, not a browser: it sends no Origin and no Access assertion, and is
authenticated by its machine token alone, which core resolves to one machine id,
and again once the socket is registered: a removal between the two found no
socket to close.
The session socket is a browser: Access first, then the session must exist in
core, and only then is it accepted.
"""
import asyncio
import json
import logging

from fastapi import APIRouter, WebSocket
from fastapi.concurrency import run_in_threadpool
from starlette.websockets import WebSocketState

from wm_panel import access, relay, upstream

log = logging.getLogger("wm-panel.ws")

router = APIRouter()

# The browser's first frame names its streams; a socket that says nothing in
# this long is closed.
STREAMS_TIMEOUT_SECONDS = 5.0

# Only these origins run in the platform's tmux, so only they have a terminal.
TERMINAL_ORIGINS = ("platform", "local")

POLICY = 1008     # refused: bad credentials, unknown session, bad first frame
UNAVAILABLE = 1011  # core did not answer


@router.websocket("/ws/agent")
async def agent_socket(ws: WebSocket) -> None:
    token = ws.headers.get("x-wm-machine-token", "")
    if not token:
        await ws.close(code=POLICY)
        return
    try:
        status, body = await run_in_threadpool(
            upstream.call, "GET", "/api/machine/whoami", token=token)
    except upstream.UpstreamDown:
        await ws.close(code=UNAVAILABLE)
        return
    except upstream.UpstreamMisconfigured:
        await ws.close(code=POLICY)
        return
    machine_id = body.get("machine_id") if isinstance(body, dict) else None
    if status != 200 or type(machine_id) is not int:
        await ws.close(code=POLICY)
        return
    await ws.accept()

    async def still_paired() -> bool:
        # Only a refused token (401/403) or a token for another machine ends the socket; a core
        # that is down or fails keeps it, as the handshake already checked it.
        try:
            status, body = await run_in_threadpool(
                upstream.call, "GET", "/api/machine/whoami", token=token)
        except upstream.UpstreamMisconfigured:
            return False
        except upstream.UpstreamDown:
            return True
        if status != 200:
            return True
        return isinstance(body, dict) and body.get("machine_id") == machine_id

    await relay.serve_agent(ws, machine_id, still_paired)


@router.websocket("/ws/session/{session_id}")
async def session_socket(ws: WebSocket, session_id: str) -> None:
    # A key refetch is a blocking HTTP call: off the loop, as in the HTTP middleware.
    if not await run_in_threadpool(access.verify_websocket, ws):
        await ws.close(code=POLICY)
        return
    if not relay.is_session_id(session_id):
        await ws.close(code=POLICY)
        return
    try:
        status, body = await run_in_threadpool(upstream.call, "GET", f"/api/sessions/{session_id}")
    except upstream.UpstreamDown:
        await ws.close(code=UNAVAILABLE)
        return
    except upstream.UpstreamMisconfigured:
        log.error("upstream rejected the panel token")
        await ws.close(code=POLICY)
        return
    session = body.get("session") if isinstance(body, dict) else None
    machine_id = session.get("machine_id") if isinstance(session, dict) else None
    if status != 200 or type(machine_id) is not int:
        await ws.close(code=POLICY)
        return
    await ws.accept()

    streams = await _streams(ws)
    if streams is None:
        if ws.client_state != WebSocketState.DISCONNECTED:
            await ws.close(code=POLICY)
        return
    if session.get("origin") not in TERMINAL_ORIGINS:
        streams.discard("terminal")
    viewer = relay.registry.attach_viewer(ws, session_id, machine_id, frozenset(streams))
    await relay.serve_viewer(ws, viewer)


async def _streams(ws: WebSocket) -> set[str] | None:
    """The first frame, `{"t": "streams", "terminal": bool, "chat": bool}`, as the
    set of streams asked for; None for anything else or for silence."""
    try:
        message = await asyncio.wait_for(ws.receive(), STREAMS_TIMEOUT_SECONDS)
    except TimeoutError:
        return None
    if message["type"] != "websocket.receive" or message.get("text") is None:
        return None
    try:
        frame = json.loads(message["text"])
    except ValueError:
        return None
    if not isinstance(frame, dict) or frame.get("t") != "streams":
        return None
    terminal, chat = frame.get("terminal"), frame.get("chat")
    if not isinstance(terminal, bool) or not isinstance(chat, bool):
        return None
    return {name for name, wanted in (("terminal", terminal), ("chat", chat)) if wanted}
