"""The browser-facing API shim: every route is one call to core with the panel's token.

What the browser may cause is bounded by this file, not by the UI: each route names
the body fields it forwards (`named_body`) and nothing else gets through. The Access
middleware (access.py) refuses unauthenticated and cross-origin requests before a
route runs, so no route re-checks the origin.
"""
import logging
import re
from urllib.parse import quote, urlencode

from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from wm_panel import config, relay, upstream

log = logging.getLogger("wm-panel")

# main.py includes this router without a prefix, so the prefix lives here.
router = APIRouter(prefix="/_api")

_UUID = re.compile(
    r"[0-9a-fA-F]{8}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{4}-[0-9a-fA-F]{12}"
)
_WATCHDOG_COMMANDS = ("start", "stop", "restart", "update")
_LIST_PARAMS = ("view", "machine_id", "state", "origin")
# core waits up to its `FOLDERS_WAIT_SECONDS` (15) for the machine before it answers 504
# "machine unreachable"; the panel waits longer, so that answer reaches the browser.
FOLDERS_READ_TIMEOUT = 20.0


class BadField(Exception):
    """A body field of the wrong type (answered 400)."""


def named_body(fields: dict[str, type], data: dict) -> dict:
    """The subset of `data` this call declares, type-checked, and nothing else.

    An absent field is left out rather than sent as null. The EXACT type is
    compared, not isinstance: bool is a subclass of int, so isinstance(True, int)
    would let a JSON `true` through as 1. (Copied from AW/panel/api/upstream.py:202-222.)
    """
    body = {}
    for name, want in fields.items():
        value = data.get(name)
        if value is None:
            continue
        if type(value) is not want:
            raise BadField(f"{name} must be a {want.__name__}")
        body[name] = value
    return body


async def _proxy(method: str, path: str, body: dict | None = None, *,
                 read_timeout: float = upstream.READ_TIMEOUT) -> JSONResponse:
    try:
        status, payload = await run_in_threadpool(upstream.call, method, path, body,
                                                  read_timeout=read_timeout)
    except upstream.UpstreamDown:
        return JSONResponse({"detail": "core unreachable"}, status_code=502)
    except upstream.UpstreamMisconfigured:
        log.error("upstream rejected the panel token")
        return JSONResponse({"detail": "panel misconfigured"}, status_code=503)
    return JSONResponse(payload, status_code=status)


async def _body(request: Request, fields: dict[str, type]) -> dict:
    """The named body of a request. An empty body is `{}`; anything but an object is 400."""
    raw = await request.body()
    if not raw:
        return {}
    try:
        data = await request.json()
    except ValueError:
        raise BadField("body must be a JSON object") from None
    if not isinstance(data, dict):
        raise BadField("body must be a JSON object")
    return named_body(fields, data)


async def _forward(request: Request, method: str, path: str,
                   fields: dict[str, type] | None = None) -> JSONResponse:
    try:
        body = await _body(request, fields) if fields is not None else None
    except BadField as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    return await _proxy(method, path, body)


_NEW_SESSION = {
    "machine_id": int, "cwd": str, "model": str, "effort": str, "permission_mode": str,
    "prompt": str, "title": str, "switch_to": int, "resume_from": str,
}
_RESUME = {
    "model": str, "effort": str, "permission_mode": str, "message": str, "switch_to": int,
}
_ANSWER = {"marker_id": int, "choice": str, "generation": int, "text": str}


@router.get("/sessions")
async def list_sessions(request: Request):
    params = [(k, request.query_params[k]) for k in _LIST_PARAMS if k in request.query_params]
    query = f"?{urlencode(params)}" if params else ""
    return await _proxy("GET", f"/api/sessions{query}")


@router.get("/sessions/{session_id}")
async def get_session(session_id: int):
    return await _proxy("GET", f"/api/sessions/{session_id}")


@router.post("/sessions")
async def create_session(request: Request):
    return await _forward(request, "POST", "/api/sessions", _NEW_SESSION)


@router.post("/sessions/{session_id}/stop")
async def stop_session(session_id: int):
    # The body is never read: a stop carries no arguments.
    return await _proxy("POST", f"/api/sessions/{session_id}/stop", {})


@router.post("/sessions/{session_id}/resume")
async def resume_session(session_id: int, request: Request):
    return await _forward(request, "POST", f"/api/sessions/{session_id}/resume", _RESUME)


@router.post("/sessions/{session_id}/answers")
async def answer(session_id: int, request: Request):
    return await _forward(request, "POST", f"/api/sessions/{session_id}/answers", _ANSWER)


@router.post("/sessions/{session_id}/answers/{marker_id}/reopen")
async def reopen_answer(session_id: int, marker_id: int, request: Request):
    return await _forward(
        request, "POST", f"/api/sessions/{session_id}/answers/{marker_id}/reopen",
        {"generation": int},
    )


@router.get("/commands/{command_id}")
async def get_command(command_id: str):
    if not _UUID.fullmatch(command_id):
        return JSONResponse({"detail": "not found"}, status_code=404)
    return await _proxy("GET", f"/api/commands/{command_id}")


@router.get("/machines")
async def list_machines():
    return await _proxy("GET", "/api/machines")


@router.post("/machines")
async def add_machine(request: Request):
    return await _forward(request, "POST", "/api/machines", {"name": str})


@router.patch("/machines/{machine_id}")
async def rename_machine(machine_id: int, request: Request):
    return await _forward(request, "PATCH", f"/api/machines/{machine_id}", {"name": str})


@router.delete("/machines/{machine_id}")
async def remove_machine(machine_id: int):
    return await _proxy("DELETE", f"/api/machines/{machine_id}")


@router.post("/machines/{machine_id}/switch-account")
async def switch_account(machine_id: int, request: Request):
    return await _forward(
        request, "POST", f"/api/machines/{machine_id}/switch-account", {"account": int}
    )


@router.get("/machines/{machine_id}/folders")
async def list_folders(machine_id: int, request: Request):
    path = request.query_params.get("path")
    query = f"?path={quote(path, safe='')}" if path is not None else ""
    return await _proxy("GET", f"/api/machines/{machine_id}/folders{query}",
                        read_timeout=FOLDERS_READ_TIMEOUT)


@router.get("/machines/{machine_id}/watchdog")
async def watchdog_status(machine_id: int):
    return await _proxy("GET", f"/api/machines/{machine_id}/watchdog")


@router.post("/machines/{machine_id}/watchdog/{command}")
async def watchdog_command(machine_id: int, command: str, request: Request):
    if command not in _WATCHDOG_COMMANDS:
        return JSONResponse({"detail": "not found"}, status_code=404)
    try:
        sent = await _body(request, {"tag": str})
    except BadField as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    return await _proxy(
        "POST", f"/api/machines/{machine_id}/watchdog/commands", {"command": command, **sent}
    )


@router.get("/machines/{machine_id}/history")
async def machine_history(machine_id: int):
    # The timeout is read here, at call time, so it is the module's current value.
    try:
        items = await relay.request_history(machine_id, timeout=relay.HISTORY_TIMEOUT_SECONDS)
    except relay.HistoryUnavailable as exc:
        if exc.reason == "offline":
            return JSONResponse({"detail": "machine offline"}, status_code=503)
        return JSONResponse({"detail": "machine unreachable"}, status_code=504)
    return JSONResponse({"items": items})


@router.get("/health")
async def health():
    try:
        status, core = await run_in_threadpool(upstream.call, "GET", "/api/health")
    except upstream.UpstreamDown:
        return JSONResponse({"detail": "core unreachable"}, status_code=502)
    except upstream.UpstreamMisconfigured:
        log.error("upstream rejected the panel token")
        return JSONResponse({"detail": "panel misconfigured"}, status_code=503)
    machines = None  # null, not [] - a failed read must not look like "no machines"
    try:
        m_status, m_payload = await run_in_threadpool(upstream.call, "GET", "/api/machines")
        if m_status == 200 and isinstance(m_payload, dict):
            machines = [
                {
                    "machine_id": m.get("id"), "name": m.get("name"),
                    "online": m.get("online"), "last_seen_at": m.get("last_seen_at"),
                }
                for m in m_payload.get("machines", [])
            ]
    except (upstream.UpstreamDown, upstream.UpstreamMisconfigured):
        pass
    return JSONResponse({"core": core, "machines": machines}, status_code=status)


@router.get("/config")
async def get_config():
    return JSONResponse({"install_command": config.AGENT_INSTALL})
