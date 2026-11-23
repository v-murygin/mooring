"""Settings > Telegram: the owner's own bot and the chats linked to it, one core call per route.

`PUT /bot` checks the token's format and asks Telegram's getMe itself before core stores it. A
token of another bot than the saved one is not forwarded until the browser sends `switch: true`;
until then the answer names that bot (`{"switch_to": <username>}`), so the panel can ask first.
The token is never echoed in an answer, logged or put in an error.
"""
import logging
import re

import httpx
from fastapi import APIRouter, Request
from fastapi.concurrency import run_in_threadpool
from fastapi.responses import JSONResponse

from wm_panel import upstream
from wm_panel.shim import BadField, _body, _forward, _proxy

log = logging.getLogger("wm-panel")

router = APIRouter(prefix="/_api/telegram")

TELEGRAM_API = "https://api.telegram.org"
GETME_TIMEOUT = 5.0
TOKEN_FORMAT = re.compile(r"[0-9]{5,12}:[A-Za-z0-9_-]{30,64}")
CHAT_ID = re.compile(r"-?[0-9]{1,19}")
NOT_A_TOKEN = "This is not a bot token"
REFUSED = "Telegram does not accept this token"
NO_ANSWER = "Telegram did not answer - try again"

# A transport called directly, not an httpx.Client: the client logs every request URL at INFO,
# and a Bot API URL holds the token.
_transport: httpx.BaseTransport = httpx.HTTPTransport()


class _Refused(Exception):
    """Telegram answered that the token is not a bot it knows."""


def _getme(token: str, bot_id: int) -> str:
    """The bot's username, from Telegram's own answer for this token. Raises `_Refused`, or
    `httpx.HTTPError` when Telegram did not answer; neither carries the URL."""
    request = httpx.Request(
        "GET", f"{TELEGRAM_API}/bot{token}/getMe",
        extensions={"timeout": httpx.Timeout(GETME_TIMEOUT).as_dict()},
    )
    response = _transport.handle_request(request)
    try:
        response.read()
    finally:
        response.close()
    if response.status_code in (401, 404):
        raise _Refused
    if response.status_code != 200:
        raise httpx.HTTPError("no answer")
    try:
        answer = response.json()
    except ValueError:
        raise httpx.HTTPError("no answer") from None
    if not isinstance(answer, dict):
        raise httpx.HTTPError("no answer")
    bot = answer.get("result")
    if answer.get("ok") is not True or not isinstance(bot, dict):
        raise _Refused
    username = bot.get("username")
    if bot.get("id") != bot_id or bot.get("is_bot") is not True or not isinstance(username, str):
        raise _Refused
    return username


def _refuse(status: int, detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=status)


@router.get("/bot")
async def get_bot():
    return await _proxy("GET", "/api/telegram/bot")


@router.put("/bot")
async def save_bot(request: Request):
    try:
        sent = await _body(request, {"token": str, "switch": bool})
    except BadField:
        return _refuse(400, NOT_A_TOKEN)
    token = sent.get("token")
    if token is None or not TOKEN_FORMAT.fullmatch(token):
        return _refuse(400, NOT_A_TOKEN)
    bot_id = int(token.split(":", 1)[0])
    try:
        username = await run_in_threadpool(_getme, token, bot_id)
    except _Refused:
        return _refuse(400, REFUSED)
    except httpx.HTTPError:
        return _refuse(504, NO_ANSWER)
    if not sent.get("switch"):
        try:
            status, saved = await run_in_threadpool(upstream.call, "GET", "/api/telegram/bot")
        except upstream.UpstreamDown:
            return _refuse(502, "core unreachable")
        except upstream.UpstreamMisconfigured:
            log.error("upstream rejected the panel token")
            return _refuse(503, "panel misconfigured")
        if status != 200 or not isinstance(saved, dict):
            return JSONResponse(saved, status_code=status)
        if saved.get("configured") is True and saved.get("bot_id") != bot_id:
            return JSONResponse({"switch_to": username})
    return await _proxy("PUT", "/api/telegram/bot",
                        {"token": token, "bot_id": bot_id, "username": username})


@router.delete("/bot")
async def remove_bot():
    return await _proxy("DELETE", "/api/telegram/bot")


@router.post("/test")
async def send_test():
    # The body is never read: a test carries no arguments.
    return await _proxy("POST", "/api/telegram/test", {})


@router.get("/chats")
async def list_chats():
    return await _proxy("GET", "/api/telegram/chats")


@router.post("/chats/link")
async def link_chat(request: Request):
    return await _forward(request, "POST", "/api/telegram/chats/link", {"code": str})


@router.patch("/chats/{chat_id}")
async def set_muted(chat_id: str, request: Request):
    if not CHAT_ID.fullmatch(chat_id):
        return _refuse(404, "not found")
    return await _forward(request, "PATCH", f"/api/telegram/chats/{chat_id}", {"muted": bool})


@router.delete("/chats/{chat_id}")
async def unlink_chat(chat_id: str):
    if not CHAT_ID.fullmatch(chat_id):
        return _refuse(404, "not found")
    return await _proxy("DELETE", f"/api/telegram/chats/{chat_id}")
