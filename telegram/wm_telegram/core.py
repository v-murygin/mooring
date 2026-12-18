"""core.py - telegram's HTTP client of core, and its only way to the outbox.

Stdlib only; every call is one JSON request with the WM_TELEGRAM_TOKEN bearer, and core takes
the actor from the bearer. CoreDown means the answer is unknown, CoreRefused that core said no;
neither may kill a worker thread.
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
        self.detail = detail or f"Mooring's server refused with {status}"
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
        """The next undelivered notification, claimed for this consumer: one notice to one chat
        (`chat_id`)."""
        return self.call("POST", "/api/outbox/claim").get("notification")

    def delivered(self, notification_id: int, chat_id: int,
                  telegram_message_id: int | None) -> None:
        self.call("POST", f"/api/outbox/{notification_id}/delivered",
                  {"chat_id": chat_id, "telegram_message_id": telegram_message_id})

    def release(self, notification_id: int, chat_id: int) -> None:
        self.call("POST", f"/api/outbox/{notification_id}/release", {"chat_id": chat_id})

    def refused(self, notification_id: int, chat_id: int) -> None:
        """Tell core Telegram refuses this delivery for good, so no claim offers it again."""
        self.call("POST", f"/api/outbox/{notification_id}/refused", {"chat_id": chat_id})

    def telegram_config(self) -> dict:
        """What the service follows: `{version, configured, ever_configured, bot_id, chats}`."""
        return self.call("GET", "/api/telegram/config")

    def bot_token(self) -> dict:
        """`{version, token}` of the bot saved in the panel; 404 when there is none to read."""
        return self.call("GET", "/api/telegram/bot/token")

    def import_bot(self, token: str, chat_id: int, chat_title: str) -> dict:
        """The env pair handed to core once, on the first start of an install that has one."""
        return self.call("POST", "/api/telegram/import",
                         {"token": token, "chat_id": chat_id, "chat_title": chat_title})

    def report_status(self, ok: bool, username: str | None, error: str | None,
                      version: int | None) -> None:
        """The last getMe check, for the panel. `error` is a short reason, never the token."""
        self.call("POST", "/api/telegram/status",
                  {"ok": ok, "username": username, "error": error, "version": version})

    def link_code(self, chat_id: int, title: str) -> dict:
        """A one-time code for an unlinked chat, `{code, expires_at}`; 429 when one was sent a
        moment ago or the chat is past its hourly cap."""
        return self.call("POST", "/api/telegram/link-codes", {"chat_id": chat_id, "title": title})

    def command_detail(self, command_id: int) -> str | None:
        """The raw step log of one watchdog command."""
        return self.call("GET", f"/api/watchdog/commands/{command_id}").get("detail")

    def event_detail(self, event_id: int) -> str | None:
        """The raw output of one watchdog event."""
        return self.call("GET", f"/api/watchdog/events/{event_id}").get("detail")

    def topic(self, chat_id: int, session_id: int) -> dict:
        """The session's topic in a chat: `{session_id, message_thread_id | None, name}`."""
        return self.call("GET", f"/api/telegram/topics/{chat_id}/sessions/{session_id}")

    def bind_topic(self, chat_id: int, session_id: int, topic_id: int) -> dict:
        """Bind a topic to a session; the first binding wins: `{session_id, message_thread_id,
        created}` carries the stored id."""
        return self.call("PUT", f"/api/telegram/topics/{chat_id}/sessions/{session_id}",
                         {"message_thread_id": topic_id})

    def drop_topic(self, chat_id: int, session_id: int, topic_id: int) -> bool:
        """Drop a binding when core still stores this id; whether it did."""
        return self.call("POST", f"/api/telegram/topics/{chat_id}/sessions/{session_id}/drop",
                         {"message_thread_id": topic_id}).get("dropped", False)

    def topic_target(self, chat_id: int, topic_id: int) -> dict:
        """What a message typed in a topic reaches, in the shape of a reply's target; 404 when
        the topic is bound to no session."""
        return self.call("GET", f"/api/telegram/topics/{chat_id}/by-id/{topic_id}")

    def archived_topics(self, limit: int = 10) -> list[dict]:
        """Bindings of archived sessions, `{chat_id, session_id, message_thread_id}` each."""
        return self.call("GET", f"/api/telegram/topics/archived?limit={limit}").get("topics", [])
