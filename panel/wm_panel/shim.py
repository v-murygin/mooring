"""The browser-facing API shim: every route is one call to core with the panel's token.

What the browser may cause is bounded by this file, not by the UI: each route names
the body fields it forwards (`named_body`) and nothing else gets through. The Access
middleware (access.py) refuses unauthenticated and cross-origin requests before a
route runs, so no route re-checks the origin.
"""
import logging
import re
from urllib.parse import quote, unquote, urlencode

from fastapi import APIRouter, Request, Response
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from wm_panel import config, push, relay, upstream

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
    would let a JSON `true` through as 1.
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
    if status == 204:
        return Response(status_code=204)     # a 204 has no body, not `null`
    return JSONResponse(payload, status_code=status)


async def _body(request: Request, fields: dict[str, type], clearable: tuple[str, ...] = ()) -> dict:
    """The named body of a request. An empty body is `{}`; anything but an object is 400.

    A key in `clearable` present as an explicit null is kept as null."""
    raw = await request.body()
    if not raw:
        return {}
    try:
        data = await request.json()
    except ValueError:
        raise BadField("body must be a JSON object") from None
    if not isinstance(data, dict):
        raise BadField("body must be a JSON object")
    body = named_body(fields, data)
    body.update({name: None for name in clearable if name in data and data[name] is None})
    return body


async def _forward(request: Request, method: str, path: str,
                   fields: dict[str, type] | None = None) -> JSONResponse:
    try:
        body = await _body(request, fields) if fields is not None else None
    except BadField as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    return await _proxy(method, path, body)


_NEW_SESSION = {
    "machine_id": int, "cwd": str, "agent": str, "model": str, "effort": str,
    "permission_mode": str, "prompt": str, "title": str, "account": int, "resume_from": str,
    "fork_from": int, "fork_at": str, "worktree": bool, "carry_from": dict,
}
_RESUME = {
    "agent": str, "model": str, "effort": str, "permission_mode": str, "message": str, "account": int,
}
_ANSWER = {"marker_id": int, "generation": int, "decision": str, "answers": list}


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
    # No `account` keeps the session's pin; an explicit null unpins, so it is forwarded.
    try:
        body = await _body(request, _RESUME, clearable=("account",))
    except BadField as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    return await _proxy("POST", f"/api/sessions/{session_id}/resume", body)


@router.post("/sessions/{session_id}/handoff")
async def handoff_session(session_id: int):
    # The body is never read: Continue on the Mac carries no arguments.
    return await _proxy("POST", f"/api/sessions/{session_id}/handoff", {})


@router.post("/sessions/archive-ended")
async def archive_ended(request: Request):
    return await _forward(request, "POST", "/api/sessions/archive-ended", {"machine_id": int})


@router.post("/sessions/{session_id}/archive")
async def archive_session(session_id: int):
    return await _proxy("POST", f"/api/sessions/{session_id}/archive", {})


@router.post("/sessions/{session_id}/title")
async def rename_session(session_id: int, request: Request):
    # null clears the owner's name, so the agent's shows again: it is forwarded.
    try:
        body = await _body(request, {"title": str}, clearable=("title",))
    except BadField as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    return await _proxy("POST", f"/api/sessions/{session_id}/title", body)


@router.post("/sessions/{session_id}/unarchive")
async def unarchive_session(session_id: int):
    return await _proxy("POST", f"/api/sessions/{session_id}/unarchive", {})


@router.post("/sessions/{session_id}/worktree/remove")
async def remove_worktree(session_id: int):
    return await _proxy("POST", f"/api/sessions/{session_id}/worktree/remove", {})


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
    # Core revokes the token; the agent's open socket lives here and is closed here.
    response = await _proxy("DELETE", f"/api/machines/{machine_id}")
    if response.status_code == 200:
        await relay.registry.close_agent(machine_id)
    return response


@router.post("/machines/{machine_id}/switch-account")
async def switch_account(machine_id: int, request: Request):
    return await _forward(
        request, "POST", f"/api/machines/{machine_id}/switch-account", {"account": int}
    )


@router.get("/join-requests")
async def list_join_requests():
    return await _proxy("GET", "/api/join-requests")


@router.post("/join-requests/{request_id}/approve")
async def approve_join(request_id: str, request: Request):
    if not _UUID.fullmatch(request_id):
        return JSONResponse({"detail": "not found"}, status_code=404)
    return await _forward(request, "POST", f"/api/join-requests/{request_id}/approve",
                          {"name": str})


@router.post("/join-requests/{request_id}/deny")
async def deny_join(request_id: str):
    # The body is never read: a denial carries no arguments.
    if not _UUID.fullmatch(request_id):
        return JSONResponse({"detail": "not found"}, status_code=404)
    return await _proxy("POST", f"/api/join-requests/{request_id}/deny")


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


# --- reads from the agent and uploads to it ----------------------------------------------
#
# The session's machine and folder come from core, never from the browser, which names only
# the `files` query text and the `diff` path. Contents are never logged.

MAX_FILES_QUERY_CHARS = 200
MAX_PATH_CHARS = 4096
MAX_UPLOAD_BYTES = 20 * 1024 * 1024
MAX_FILENAME_CHARS = 255

_QUERY_UNAVAILABLE = {"offline": (503, "machine offline"),
                      "timeout": (504, "machine did not answer")}

# Type -> its magic prefixes; None for text, which must decode as UTF-8 instead.
_UPLOAD_TYPES: dict[str, tuple[bytes, ...] | None] = {
    "image/png": (b"\x89PNG\r\n\x1a\n",),
    "image/jpeg": (b"\xff\xd8\xff",),
    "image/gif": (b"GIF87a", b"GIF89a"),
    "image/webp": (b"RIFF",),                 # and "WEBP" at offset 8, checked below
    "application/pdf": (b"%PDF-",),
    **dict.fromkeys(("text/plain", "text/markdown", "text/csv", "text/x-log", "text/yaml",
                     "text/x-yaml", "application/yaml", "application/x-yaml", "application/json",
                     "text/x-diff", "text/x-patch"), None),
}
# A browser sends no type (or a generic one) for many text files; the extension decides.
_TYPE_BY_EXTENSION = {
    ".png": "image/png", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".gif": "image/gif",
    ".webp": "image/webp", ".pdf": "application/pdf",
    **dict.fromkeys((".txt", ".md", ".log", ".json", ".csv", ".yaml", ".yml", ".diff", ".patch"),
                    "text/plain"),
}


async def _session_row(session_id: int) -> tuple[dict | None, JSONResponse | None]:
    """The session as core has it, or the response that answers the browser instead."""
    try:
        status, payload = await run_in_threadpool(upstream.call, "GET",
                                                  f"/api/sessions/{session_id}")
    except upstream.UpstreamDown:
        return None, JSONResponse({"detail": "core unreachable"}, status_code=502)
    except upstream.UpstreamMisconfigured:
        log.error("upstream rejected the panel token")
        return None, JSONResponse({"detail": "panel misconfigured"}, status_code=503)
    session = payload.get("session") if isinstance(payload, dict) else None
    if status != 200:
        return None, JSONResponse(payload, status_code=status)
    if not isinstance(session, dict) or type(session.get("machine_id")) is not int:
        return None, JSONResponse({"detail": "core answered without a session"}, status_code=502)
    return session, None


async def _query(session_id: int, op: str, args: dict) -> JSONResponse:
    session, refusal = await _session_row(session_id)
    if refusal is not None:
        return refusal
    cwd = session.get("cwd")
    if not isinstance(cwd, str):
        return JSONResponse({"detail": "no_folder"}, status_code=409)
    try:
        # The timeout is read here, at call time, so it is the module's current value.
        data = await relay.request_query(session["machine_id"], str(session_id), cwd, op, args,
                                         timeout=relay.QUERY_TIMEOUT_SECONDS)
    except relay.QueryUnavailable as exc:
        status, detail = _QUERY_UNAVAILABLE[exc.reason]
        return JSONResponse({"detail": detail}, status_code=status)
    except relay.QueryRefused as exc:
        return JSONResponse({"detail": exc.reason}, status_code=409)
    return JSONResponse(data)


@router.get("/sessions/{session_id}/commands")
async def session_commands(session_id: int):
    return await _query(session_id, "commands", {})


@router.get("/sessions/{session_id}/files")
async def session_files(session_id: int, q: str = ""):
    if len(q) > MAX_FILES_QUERY_CHARS:
        return JSONResponse({"detail": "q is too long"}, status_code=400)
    return await _query(session_id, "files", {"q": q})


@router.get("/sessions/{session_id}/changes")
async def session_changes(session_id: int):
    return await _query(session_id, "changes", {})


@router.get("/sessions/{session_id}/diff")
async def session_diff(session_id: int, path: str = ""):
    if not path or len(path) > MAX_PATH_CHARS:
        return JSONResponse({"detail": "path is required"}, status_code=400)
    return await _query(session_id, "diff", {"path": path})


def _upload_type(content_type: str, name: str) -> str | None:
    mime = content_type.split(";", 1)[0].strip().lower()
    if mime in ("", "application/octet-stream"):
        dot = name.rfind(".")
        mime = _TYPE_BY_EXTENSION.get(name[dot:].lower(), "") if dot > 0 else ""
    return mime if mime in _UPLOAD_TYPES else None


def _content_matches(mime: str, data: bytes) -> bool:
    magic = _UPLOAD_TYPES[mime]
    if magic is None:
        if b"\x00" in data:
            return False
        try:
            data.decode("utf-8")
        except UnicodeDecodeError:
            return False
        return True
    if mime == "image/webp" and data[8:12] != b"WEBP":
        return False
    return data.startswith(magic)


def _filename(request: Request) -> str | None:
    raw = request.headers.get("x-wm-filename")
    if raw is None or len(raw) > 3 * MAX_FILENAME_CHARS:
        return None
    try:
        name = unquote(raw, errors="strict")
    except UnicodeDecodeError:
        return None
    if not name or len(name) > MAX_FILENAME_CHARS or any(ord(c) < 32 or c == "\x7f" for c in name):
        return None
    return name


async def _read_capped(request: Request) -> bytes | None:
    """The body, or None once it passes MAX_UPLOAD_BYTES (Content-Length first, then the
    stream, which a chunked body has no length for)."""
    length = request.headers.get("content-length")
    if length is not None and (not length.isdigit() or int(length) > MAX_UPLOAD_BYTES):
        return None
    chunks, size = [], 0
    async for chunk in request.stream():
        size += len(chunk)
        if size > MAX_UPLOAD_BYTES:
            return None
        chunks.append(chunk)
    return b"".join(chunks)


@router.post("/sessions/{session_id}/attachments")
async def upload_attachment(session_id: int, request: Request):
    """Raw bytes in, `201 {path, name, size}` out: the absolute path the agent wrote the
    file to."""
    name = _filename(request)
    if name is None:
        return JSONResponse({"detail": "X-WM-Filename must name the file"}, status_code=400)
    mime = _upload_type(request.headers.get("content-type", ""), name)
    if mime is None:
        return JSONResponse({"detail": "unsupported file type"}, status_code=415)
    data = await _read_capped(request)
    if data is None:
        return JSONResponse({"detail": "file too large"}, status_code=413)
    if not _content_matches(mime, data):
        return JSONResponse({"detail": "unsupported file type"}, status_code=415)
    session, refusal = await _session_row(session_id)
    if refusal is not None:
        return refusal
    if session.get("origin") != "platform" or session.get("state") == "ended":
        return JSONResponse({"detail": "this session cannot take attachments"}, status_code=409)
    try:
        path = await relay.upload(session["machine_id"], str(session_id), name, mime, data,
                                  timeout=relay.UPLOAD_TIMEOUT_SECONDS)
    except relay.QueryUnavailable as exc:
        status, detail = _QUERY_UNAVAILABLE[exc.reason]
        return JSONResponse({"detail": detail}, status_code=status)
    except relay.QueryRefused as exc:
        return JSONResponse({"detail": exc.reason}, status_code=409)
    return JSONResponse({"path": path, "name": name, "size": len(data)}, status_code=201)


# --- schedules --------------------------------------------------------------------------

_SCHEDULE = {
    "name": str, "machine_id": int, "cwd": str, "prompt": str, "title": str, "agent": str,
    "model": str, "effort": str, "permission_mode": str, "account": int, "worktree": bool,
    "recurrence": dict, "tz": str, "overlap": str, "catch_up_minutes": int, "enabled": bool,
}
_NEW_SCHEDULE = {**_SCHEDULE, "from_session": int}
_PREVIEW = {"recurrence": dict, "tz": str}


@router.get("/schedules")
async def list_schedules():
    return await _proxy("GET", "/api/schedules")


@router.post("/schedules")
async def create_schedule(request: Request):
    return await _forward(request, "POST", "/api/schedules", _NEW_SCHEDULE)


# Declared before `/schedules/{schedule_id}` routes so "preview" is never read as an id.
@router.post("/schedules/preview")
async def preview_schedule(request: Request):
    return await _forward(request, "POST", "/api/schedules/preview", _PREVIEW)


@router.get("/schedules/{schedule_id}")
async def get_schedule(schedule_id: int):
    return await _proxy("GET", f"/api/schedules/{schedule_id}")


@router.patch("/schedules/{schedule_id}")
async def patch_schedule(schedule_id: int, request: Request):
    # null is the only way to clear these two, so an explicit null is forwarded.
    try:
        body = await _body(request, _SCHEDULE, clearable=("title", "account"))
    except BadField as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    return await _proxy("PATCH", f"/api/schedules/{schedule_id}", body)


@router.delete("/schedules/{schedule_id}")
async def delete_schedule(schedule_id: int):
    return await _proxy("DELETE", f"/api/schedules/{schedule_id}")


@router.post("/schedules/{schedule_id}/run")
async def run_schedule(schedule_id: int):
    return await _proxy("POST", f"/api/schedules/{schedule_id}/run", {})


# --- web push ---------------------------------------------------------------------------

@router.get("/push/config")
async def push_config():
    keys = push.keys_from_config()
    return JSONResponse({"public_key": keys.public if keys is not None else None})


@router.get("/push/subscriptions")
async def list_push_subscriptions():
    return await _proxy("GET", "/api/push/subscriptions")


@router.post("/push/subscriptions")
async def add_push_subscription(request: Request):
    try:
        body = await _body(request, {"endpoint": str, "keys": dict, "label": str})
        if "keys" in body:
            body["keys"] = named_body({"p256dh": str, "auth": str}, body["keys"])
    except BadField as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    return await _proxy("POST", "/api/push/subscriptions", body)


@router.delete("/push/subscriptions/{subscription_id}")
async def delete_push_subscription(subscription_id: int):
    return await _proxy("DELETE", f"/api/push/subscriptions/{subscription_id}")


TEST_PUSH = {"title": "Mooring", "text": "Push notifications work on this device.",
             "kind": "test", "session_id": None, "url": "/settings"}


@router.post("/push/test")
async def push_test(request: Request):
    """One test push straight to a subscription core already stores - never to a URL the
    browser names that core does not know, so this route cannot POST anywhere else."""
    keys = push.keys_from_config()
    if keys is None:
        return JSONResponse({"detail": "Push is not configured on this panel"}, status_code=503)
    try:
        body = await _body(request, {"endpoint": str})
    except BadField as exc:
        return JSONResponse({"detail": str(exc)}, status_code=400)
    if "endpoint" not in body:
        return JSONResponse({"detail": "endpoint is required"}, status_code=400)
    try:
        status, payload = await run_in_threadpool(
            upstream.call, "POST", "/api/push/subscriptions/lookup", {"endpoint": body["endpoint"]})
    except upstream.UpstreamDown:
        return JSONResponse({"detail": "core unreachable"}, status_code=502)
    except upstream.UpstreamMisconfigured:
        log.error("upstream rejected the panel token")
        return JSONResponse({"detail": "panel misconfigured"}, status_code=503)
    sub = payload.get("subscription") if isinstance(payload, dict) else None
    if status != 200 or not isinstance(sub, dict):
        return JSONResponse({"detail": "not a stored subscription"}, status_code=404)
    stored = {"endpoint": sub.get("endpoint"), "p256dh": sub.get("p256dh"),
              "auth": sub.get("auth")}
    if stored["endpoint"] != body["endpoint"]:
        return JSONResponse({"detail": "not a stored subscription"}, status_code=404)
    outcome = await push.deliver(push.http_post, keys, stored, push.payload(TEST_PUSH))
    return JSONResponse({"result": outcome})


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
                    "online": m.get("online"), "asleep": m.get("asleep", False),
                    "last_seen_at": m.get("last_seen_at"),
                }
                for m in m_payload.get("machines", [])
            ]
    except (upstream.UpstreamDown, upstream.UpstreamMisconfigured):
        pass
    return JSONResponse({"core": core, "machines": machines}, status_code=status)


@router.get("/config")
async def get_config():
    return JSONResponse({"install_command": config.AGENT_INSTALL})
