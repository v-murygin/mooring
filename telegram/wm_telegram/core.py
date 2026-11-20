"""core.py - telegram's HTTP client of core, and its only way to the outbox.

Stdlib only (urllib.request): this container installs nothing, so it cannot
reach Postgres even by accident. Every read and every write is one authenticated
JSON call to core, which stays the single Postgres client in the system.

The bearer is WM_TELEGRAM_TOKEN. core decides the actor from which bearer
matched (`telegram`), so nothing here needs to - or may - name an actor in a
body.

Two failure shapes, and they are different decisions for the caller:
CoreDown means the answer is unknown (core unreachable, timed out, or answered
nonsense), CoreRefused means core answered and said no. Neither may reach a
worker thread as an unhandled exception, because a dead thread is a bot that
stops answering without logging anything.
"""

import http.client
import json
import urllib.error
import urllib.request

# Long enough for core's per-request Postgres connection under load, short
# enough that a wedged core cannot hold a worker thread past Telegram's own
# long-poll window.
DEFAULT_TIMEOUT = 15
# A refusal detail may be rendered into a Telegram message; keep it small.
DETAIL_CHARS = 300


class CoreDown(Exception):
    """core could not be reached, or did not answer intelligibly."""


class CoreRefused(Exception):
    """core answered with a 4xx/5xx. `detail` is what a message should show."""

    def __init__(self, status, detail=""):
        self.status = status
        self.detail = detail or f"core refused with {status}"
        super().__init__(self.detail)


def _detail_of(error):
    """The human half of a refusal body, for rendering.

    core's refusals are `{"detail": ...}`; anything else (a proxy's HTML 502, an
    empty body) falls back to the raw text, so a caller always has something to
    show rather than an empty string.
    """
    try:
        raw = error.read().decode("utf-8", "replace")
    except (OSError, ValueError):  # pragma: no cover - body already consumed upstream
        return ""
    try:
        parsed = json.loads(raw)
    except ValueError:
        return raw.strip()[:DETAIL_CHARS]
    if isinstance(parsed, dict):
        detail = parsed.get("detail") or parsed.get("error")
        if detail:
            return str(detail)[:DETAIL_CHARS]
    return raw.strip()[:DETAIL_CHARS]


class Core:
    """A client of one core."""

    def __init__(self, base_url: str, token: str, timeout: float = DEFAULT_TIMEOUT):
        self.url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def call(self, method: str, path: str, body: dict | None = None) -> dict:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        headers = {"Authorization": f"Bearer {self.token}"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        try:
            # Built inside the try on purpose: an unset WM_CORE_URL makes this a
            # bare path and Request raises ValueError, which is a core we cannot
            # reach rather than a crash in the caller's thread.
            request = urllib.request.Request(
                self.url + path, data=data, headers=headers, method=method
            )
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                raw = response.read().decode("utf-8")
        except urllib.error.HTTPError as err:  # subclass of URLError - first
            raise CoreRefused(err.code, _detail_of(err)) from err
        # http.client.HTTPException is none of the others - not an OSError, not
        # a ValueError - and urllib does not wrap it. A truncated body
        # (IncompleteRead) or a mangled status line (BadStatusLine) is what a
        # core container torn down mid-response puts on the wire, and without
        # this name it would escape as neither failure shape and kill the
        # calling thread.
        except (urllib.error.URLError, TimeoutError, OSError, ValueError,
                http.client.HTTPException) as err:
            raise CoreDown(f"{method} {path}: {err}") from err
        if not raw.strip():
            return {}
        try:
            return json.loads(raw)
        except ValueError as err:
            raise CoreDown(f"{method} {path}: malformed response") from err

    def claim(self) -> dict | None:
        """The next undelivered notification row, claimed for this consumer."""
        return self.call("POST", "/api/outbox/claim").get("notification")

    def delivered(self, notification_id: int, telegram_message_id: int | None) -> None:
        self.call("POST", f"/api/outbox/{notification_id}/delivered",
                  {"telegram_message_id": telegram_message_id})

    def release(self, notification_id: int) -> None:
        self.call("POST", f"/api/outbox/{notification_id}/release")

    def refused(self, notification_id: int) -> None:
        """Tell core Telegram refuses this row for good, so no claim offers it again."""
        self.call("POST", f"/api/outbox/{notification_id}/refused")
