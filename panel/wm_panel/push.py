"""The web push sender: a second, independent consumer of core's outbox (spec P13).

One background task, started with the app when both VAPID keys are set. Every
`interval` seconds it asks core for the next row to push; core answers it with every
stored subscription (or nothing) and has already left out rows Telegram would not
ring for, suppressed rows and rows older than ten minutes. Each subscription gets one
encrypted POST; the outcome per subscription goes back to core, which deletes the
gone ones and counts failures.

LOGS CARRY COUNTS AND STATUS CODES ONLY: never a title, a text, an endpoint or a key.
"""
import asyncio
import contextlib
import json
import logging
import time
from typing import Literal, NamedTuple

import httpx

from wm_panel import config, webpush

log = logging.getLogger("wm-panel.push")

BODY_CHARS = 200                 # owner decision D7: the text, cut to 200 characters
MAX_PAYLOAD_BYTES = 3 * 1024     # before encryption
KIND_CHARS = 32
URL_CHARS = 64                   # a panel path the notification names itself (the test push)
TTL_SECONDS = 3600
HIGH_URGENCY = frozenset({"needs_input", "failed", "machine_down"})
POST_TIMEOUT_SECONDS = 10.0
MAX_BACKOFF_SECONDS = 60.0

Outcome = Literal["ok", "gone", "failed"]


class VapidKeys(NamedTuple):
    public: str
    private: str
    subject: str


class CoreRefused(Exception):
    """core answered the claim or the report with something other than 200."""


def keys_from_config() -> VapidKeys | None:
    """The panel's VAPID keys, or None when either is unset or the pair does not match.

    A mismatched pair would make every push service answer 403, so it is refused here,
    once, rather than counted as twenty failures per device."""
    public, private = config.VAPID_PUBLIC_KEY, config.VAPID_PRIVATE_KEY
    if not public or not private:
        return None
    try:
        derived = webpush.b64url_encode(webpush.public_bytes(webpush.private_key(private)
                                                             .public_key()))
    except ValueError:
        derived = None
    if derived != public.rstrip("="):
        log.error("WM_VAPID_PUBLIC_KEY and WM_VAPID_PRIVATE_KEY are not one key pair; push off")
        return None
    return VapidKeys(public.rstrip("="), private, config.VAPID_SUBJECT)


def _own_path(url: object) -> str | None:
    """A same-origin panel path of at most URL_CHARS characters, else None."""
    if isinstance(url, str) and url.startswith("/") and not url.startswith("//") \
            and len(url) <= URL_CHARS:
        return url
    return None


def payload(notification: dict) -> bytes:
    """`{title, body, url, kind, session_id}` as UTF-8 JSON, at most MAX_PAYLOAD_BYTES.

    Title and text are cut to BODY_CHARS characters and the kind to KIND_CHARS, so the JSON
    is at most a few hundred octets over 2 * 4 * BODY_CHARS. `ensure_ascii=False`: an
    escaped emoji costs twelve octets, its UTF-8 four. The url is the notification's own
    `url` when it is a short panel path (the test push opens Settings), else the session,
    else the Machines page."""
    session_id = notification.get("session_id")
    if not isinstance(session_id, int) or isinstance(session_id, bool):
        session_id = None
    kind = notification.get("kind")
    url = _own_path(notification.get("url"))
    if url is None:
        url = f"/sessions/{session_id}" if session_id is not None else "/machines"
    out = {
        "title": str(notification.get("title") or "")[:BODY_CHARS],
        "body": str(notification.get("text") or "")[:BODY_CHARS],
        "url": url,
        "kind": kind[:KIND_CHARS] if isinstance(kind, str) else None,
        "session_id": session_id,
    }
    data = json.dumps(out, ensure_ascii=False, separators=(",", ":")).encode()
    assert len(data) <= MAX_PAYLOAD_BYTES
    return data


async def http_post(url: str, headers: dict[str, str], body: bytes) -> int:
    """One POST to a push service; the status code. Redirects are not followed."""
    async with httpx.AsyncClient(timeout=POST_TIMEOUT_SECONDS) as client:
        response = await client.post(url, headers=headers, content=body)
    return response.status_code


async def deliver(post, keys: VapidKeys, subscription: dict, data: bytes, *,
                  urgency: str = "normal", topic: str | None = None) -> Outcome:
    """Encrypt `data` to one subscription and POST it: 201/202 ok, 404/410 gone, else failed."""
    try:
        endpoint = subscription["endpoint"]
        body = webpush.encrypt(data, subscription["p256dh"], subscription["auth"])
        headers = {
            "TTL": str(TTL_SECONDS),
            "Urgency": urgency,
            "Content-Encoding": "aes128gcm",
            "Content-Type": "application/octet-stream",
            **webpush.vapid_headers(endpoint, keys.private, keys.public, keys.subject,
                                    int(time.time())),
        }
        if topic is not None:
            headers["Topic"] = topic
        status = await post(endpoint, headers, body)
    except Exception as exc:  # noqa: BLE001 - one device's failure is that device's
        # The type only: an httpx error's text names the URL.
        log.warning("push send failed: %s", type(exc).__name__)
        return "failed"
    if status in (201, 202):
        return "ok"
    if status in (404, 410):
        return "gone"
    log.warning("push service answered %s", status)
    return "failed"


def _is_subscription(sub) -> bool:
    return (isinstance(sub, dict) and type(sub.get("id")) is int
            and all(isinstance(sub.get(k), str) for k in ("endpoint", "p256dh", "auth")))


class PushSender:
    """`core_call(method, path, body) -> (status, payload)` is `upstream.call` (blocking, run
    in a thread); `http_post(url, headers, body) -> status` is `http_post` above."""

    def __init__(self, core_call, http_post, keys: VapidKeys | None, *, interval: float = 2.0):
        self._core_call = core_call
        self._post = http_post
        self._keys = keys
        self._interval = interval

    async def _core(self, method: str, path: str, body: dict) -> object:
        status, answer = await asyncio.to_thread(self._core_call, method, path, body)
        if status != 200:
            raise CoreRefused(status)
        return answer

    async def run_once(self) -> int:
        """Claim one row and push it to every subscription; the number of POSTs made."""
        if self._keys is None:
            return 0
        answer = await self._core("POST", "/api/outbox/push/claim", {})
        notification = answer.get("notification") if isinstance(answer, dict) else None
        if not isinstance(notification, dict) or type(notification.get("id")) is not int:
            return 0
        subscriptions = [s for s in answer.get("subscriptions") or [] if _is_subscription(s)]
        data = payload(notification)
        urgency = "high" if notification.get("kind") in HIGH_URGENCY else "normal"
        session_id = json.loads(data)["session_id"]
        topic = f"session-{session_id}" if session_id is not None else None
        results: dict[str, list[int]] = {"ok": [], "gone": [], "failed": []}
        for sub in subscriptions:
            outcome = await deliver(self._post, self._keys, sub, data, urgency=urgency,
                                    topic=topic)
            results[outcome].append(sub["id"])
        await self._core("POST", f"/api/outbox/{notification['id']}/pushed", results)
        log.info("pushed notification %s: %d ok, %d gone, %d failed", notification["id"],
                 len(results["ok"]), len(results["gone"]), len(results["failed"]))
        return len(subscriptions)

    async def run(self, stop: asyncio.Event) -> None:
        """Until `stop` is set. A core that is down or refuses backs off, doubling up to
        MAX_BACKOFF_SECONDS; nothing here raises. A row pushed is followed at once by the
        next claim, so a burst drains without waiting `interval` per row."""
        if self._keys is None:
            return
        delay = self._interval
        while not stop.is_set():
            try:
                sent = await self.run_once()
            except Exception as exc:  # noqa: BLE001 - the loop outlives any one failure
                log.warning("push claim failed: %s; next try in %.1f s", type(exc).__name__,
                            delay)
                sent = 0
                wait, delay = delay, min(delay * 2, MAX_BACKOFF_SECONDS)
            else:
                wait, delay = self._interval, self._interval
            if sent:
                continue
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(stop.wait(), wait)
