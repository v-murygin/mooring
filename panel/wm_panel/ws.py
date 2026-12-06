"""The socket routes: each machine's agent in, each browser's session and machine shell out.

Both are authenticated here, before `relay` sees a frame. The agent socket is
the daemon, not a browser: it sends no Origin and no Access assertion, and is
authenticated by its machine token alone, which core resolves to one machine id,
and again once the socket is registered: a removal between the two found no
socket to close.
The session socket is a browser: Access first, then the session must exist in
core, and only then is it accepted.
The shell socket is a browser too: Access first, then an agent must be connected, then core
must admit the open (it writes the notice), and only then is it handed to `shell`.
"""
import asyncio
import json
import logging
import time
import uuid

from fastapi import APIRouter, WebSocket
from fastapi.concurrency import run_in_threadpool
from starlette.websockets import WebSocketState

from wm_panel import access, relay, shell, upstream

log = logging.getLogger("wm-panel.ws")

router = APIRouter()

# The browser's first frame names its streams; a socket that says nothing in
# this long is closed.
STREAMS_TIMEOUT_SECONDS = 5.0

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
    viewer = relay.registry.attach_viewer(ws, session_id, machine_id, frozenset(streams))
    await relay.serve_viewer(ws, viewer)


@router.websocket("/ws/shell/{machine_id}")
async def shell_socket(ws: WebSocket, machine_id: str) -> None:
    if not await run_in_threadpool(access.verify_websocket, ws):
        await ws.close(code=POLICY)
        return
    if not shell.is_machine_id(machine_id):
        await ws.close(code=POLICY)
        return
    machine = int(machine_id)
    started = time.monotonic()
    if not relay.registry.has_agent(machine):
        await ws.accept()
        shell.log_line("refused", machine, "offline", started)
        await shell.close_with(ws, "offline")
        return
    viewer_id = uuid.uuid4().hex
    try:
        status, _ = await run_in_threadpool(
            upstream.call, "POST", f"/api/machines/{machine}/shell", {"viewer": viewer_id})
    except upstream.UpstreamDown:
        shell.log_line("refused", machine, "core_down", started)
        await ws.close(code=UNAVAILABLE)
        return
    except upstream.UpstreamMisconfigured:
        log.error("upstream rejected the panel token")
        await ws.close(code=POLICY)
        return
    if status != 200:
        shell.log_line("refused", machine, f"core_{status}", started)
        await ws.close(code=POLICY)
        return
    await ws.accept()
    await shell.serve_shell(ws, machine, viewer_id)


async def _streams(ws: WebSocket) -> set[str] | None:
    """The first frame, `{"t": "streams", "chat": bool}` and nothing else, as the set of
    streams asked for; None for anything else or for silence."""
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
    if not isinstance(frame, dict) or set(frame) != {"t", "chat"} or frame["t"] != "streams":
        return None
    if not isinstance(frame["chat"], bool):
        return None
    return {"chat"} if frame["chat"] else set()
