"""tgapi.py - the Telegram Bot API transport.

Stdlib only. One method per Bot API call the bot makes; every call is one
authenticated POST (getUpdates is a GET) and returns Telegram's `result`.
A failed call raises what urllib raises: HTTPError for an answer, URLError or
OSError for a transport failure. Callers decide what each means.

Each client carries one Pacer, shared by every thread that calls through it: a 429 with a
`retry_after` on any call holds the calls after it for that long, and a held call fails fast with
a 429 of its own carrying the seconds left, so callers handle it like Telegram's. getUpdates is
not paced.
"""

import html
import json
import math
import threading
import time
import urllib.error
import urllib.request
import uuid

API_BASE = "https://api.telegram.org"


def esc(value) -> str:
    """Escape one interpolated value for parse_mode HTML.

    Telegram rejects the entire message with a 400 if a free-text value carries
    a stray '<' or '&', so every value that reaches a message goes through
    here. None renders as the empty string.
    """
    return html.escape("" if value is None else str(value), quote=False)


def _error_body(err: urllib.error.HTTPError) -> str:
    # An answer body can be read once; kept on the error so every helper below sees it.
    cached = getattr(err, "_wm_body", None)
    if cached is not None:
        return cached
    try:
        body = err.read().decode("utf-8", "replace")
    except (OSError, ValueError, AttributeError):
        body = ""
    err._wm_body = body
    return body


def _error_json(err) -> dict:
    if not isinstance(err, urllib.error.HTTPError):
        return {}
    try:
        parsed = json.loads(_error_body(err))
    except ValueError:
        return {}
    return parsed if isinstance(parsed, dict) else {}


def error_description(err) -> str:
    """Telegram's `description` of a refused call ("Bad Request: message to edit not
    found"), or "" when `err` is no Telegram answer or carries none."""
    description = _error_json(err).get("description")
    return description if isinstance(description, str) else ""


def retry_after(err) -> int | None:
    """The seconds a 429 asks to wait (`parameters.retry_after`), else None."""
    if not isinstance(err, urllib.error.HTTPError) or err.code != 429:
        return None
    seconds = (_error_json(err).get("parameters") or {}).get("retry_after")
    return seconds if isinstance(seconds, int) and seconds > 0 else None


TOPIC_GONE_MARKERS = ("thread not found", "topic_deleted", "topic not found", "topic_id_invalid")


def topic_gone(err) -> bool:
    """True for a 400 that says the topic a call named no longer exists. Only an
    optimisation: delivery never depends on it to keep a notice."""
    if not isinstance(err, urllib.error.HTTPError) or err.code != 400:
        return False
    description = error_description(err).lower()
    return any(marker in description for marker in TOPIC_GONE_MARKERS)


class Pacer:
    """The hold one bot is under after a 429. Thread safe: the poll and delivery loops share it."""

    def __init__(self, clock=time.monotonic):
        self._clock = clock
        self._lock = threading.Lock()
        self._until = 0.0

    def hold(self, seconds: int) -> None:
        """Hold every call for `seconds` from now; a longer hold already set stays."""
        with self._lock:
            self._until = max(self._until, self._clock() + seconds)

    def remaining(self) -> int:
        """Whole seconds left on the hold, rounded up; 0 when there is none."""
        with self._lock:
            left = self._until - self._clock()
        return math.ceil(left) if left > 0 else 0


def held(method: str, seconds: int) -> urllib.error.HTTPError:
    """The 429 a held call raises without reaching Telegram, read by `retry_after` like
    Telegram's own. Its URL carries no token."""
    err = urllib.error.HTTPError(f"{API_BASE}/{method}", 429, "Too Many Requests", None, None)
    err._wm_body = json.dumps({
        "ok": False, "error_code": 429, "description": f"Too Many Requests: retry after {seconds}",
        "parameters": {"retry_after": seconds}})
    return err


# Never held, only able to set a hold: it stops a button's spinner and carries the
# "Telegram is busy" toast.
UNHELD = frozenset({"answerCallbackQuery"})


def rich_refused(err) -> bool:
    """True for a 4xx other than 401 and 429 on a rich send or edit: Telegram does not know the
    method or cannot take the rich content, and the plain text is sent instead. A 401 is about
    the bot's token, which the plain call would meet again; a 429 is about the moment."""
    return (isinstance(err, urllib.error.HTTPError) and 400 <= err.code < 500
            and err.code not in (401, 429))


def method_unknown(err) -> bool:
    """True for the 404 Telegram answers to a method it does not know."""
    return isinstance(err, urllib.error.HTTPError) and err.code == 404


class TelegramApi:
    def __init__(self, token: str, clock=time.monotonic):
        self.token = token
        self.pacer = Pacer(clock)
        # False once Telegram answered sendRichMessage with "method unknown": this bot then
        # sends every screen as plain HTML.
        self.rich_messages = True

    def _post(self, method: str, payload: dict | None = None, *, body: bytes | None = None,
              content_type: str = "application/json"):
        """One call through the pacer: while held it fails fast; a 429 with `retry_after` holds
        the calls after it. The call carries `payload` as JSON, or `body` as it is (an upload)."""
        if method not in UNHELD:
            seconds = self.pacer.remaining()
            if seconds:
                raise held(method, seconds)
        if body is None:
            body = json.dumps(payload).encode("utf-8")
        try:
            return self._call(method, body, content_type)
        except urllib.error.HTTPError as err:
            seconds = retry_after(err)
            if seconds:
                self.pacer.hold(seconds)
            raise

    def _call(self, method: str, body: bytes, content_type: str):
        url = f"{API_BASE}/bot{self.token}/{method}"
        req = urllib.request.Request(
            url, data=body, headers={"Content-Type": content_type}, method="POST"
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8")).get("result")

    def send_message(self, chat_id, text, reply_markup=None, parse_mode="HTML",
                     silent=False, reply_to=None, force_reply=False,
                     link_preview=True, force_reply_placeholder=None,
                     message_thread_id=None) -> dict:
        # reply_to attaches the message to an earlier one. allow_sending_without_reply
        # is on so a deleted original degrades to a plain message rather than a
        # 400 that leaves the owner with silence.
        if force_reply and reply_markup is not None:
            raise ValueError("force_reply and reply_markup are exclusive")
        if force_reply_placeholder is not None and not force_reply:
            raise ValueError("force_reply_placeholder needs force_reply")
        payload = {"chat_id": chat_id, "text": str(text)}
        if silent:
            payload["disable_notification"] = True
        if not link_preview:
            payload["link_preview_options"] = {"is_disabled": True}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if force_reply:
            payload["reply_markup"] = {"force_reply": True}
            if force_reply_placeholder is not None:
                payload["reply_markup"]["input_field_placeholder"] = force_reply_placeholder
        elif reply_markup is not None:
            payload["reply_markup"] = reply_markup
        if reply_to is not None:
            payload["reply_parameters"] = {
                "message_id": reply_to, "allow_sending_without_reply": True,
            }
        if message_thread_id is not None:
            payload["message_thread_id"] = message_thread_id
        return self._post("sendMessage", payload)

    def edit_message(self, chat_id, message_id, text, reply_markup=None) -> dict | None:
        """Replace a message in place. Telegram 400s with "message is not
        modified" when the new text and markup match what is already there - a
        refresh that changed nothing is a normal outcome, so it returns None."""
        payload = {
            "chat_id": chat_id,
            "message_id": message_id,
            "text": str(text),
            "parse_mode": "HTML",
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        return self._edit("editMessageText", payload)

    def send_rich_message(self, chat_id, html, reply_markup=None, reply_to=None,
                          message_thread_id=None, silent=False) -> dict:
        """sendRichMessage with `rich_message.html` (Bot API 10.1). `reply_to` is kept as in
        send_message: a deleted original still sends, as no reply."""
        payload = {"chat_id": chat_id, "rich_message": {"html": str(html)}}
        if silent:
            payload["disable_notification"] = True
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        if reply_to is not None:
            payload["reply_parameters"] = {
                "message_id": reply_to, "allow_sending_without_reply": True,
            }
        if message_thread_id is not None:
            payload["message_thread_id"] = message_thread_id
        return self._post("sendRichMessage", payload)

    def edit_rich_message(self, chat_id, message_id, html, reply_markup=None) -> dict | None:
        """editMessageText with `rich_message` in place of `text`; "not modified" is None, as in
        edit_message."""
        payload = {
            "chat_id": chat_id,
            "message_id": message_id,
            "rich_message": {"html": str(html)},
        }
        if reply_markup is not None:
            payload["reply_markup"] = reply_markup
        return self._edit("editMessageText", payload)

    def send_document(self, chat_id, name: str, content: bytes, mime: str, caption=None,
                      message_thread_id=None, silent=False) -> dict:
        """sendDocument: `content` uploaded from memory as a new file named `name`, in one
        multipart/form-data body; the caption is plain text."""
        fields = {"chat_id": chat_id, "message_thread_id": message_thread_id,
                  "caption": caption, "disable_notification": "true" if silent else None}
        boundary = uuid.uuid4().hex
        parts = [f'--{boundary}\r\nContent-Disposition: form-data; name="{key}"\r\n\r\n'
                 f"{value}\r\n".encode() for key, value in fields.items() if value is not None]
        parts.append(f'--{boundary}\r\nContent-Disposition: form-data; name="document"; '
                     f'filename="{name}"\r\nContent-Type: {mime}\r\n\r\n'.encode())
        body = b"".join(parts) + content + f"\r\n--{boundary}--\r\n".encode()
        return self._post("sendDocument", body=body,
                          content_type=f"multipart/form-data; boundary={boundary}")

    def edit_reply_markup(self, chat_id, message_id, reply_markup=None) -> dict | None:
        """Replace (or, with None, remove) a message's inline keyboard."""
        payload = {
            "chat_id": chat_id,
            "message_id": message_id,
            "reply_markup": reply_markup if reply_markup is not None
            else {"inline_keyboard": []},
        }
        return self._edit("editMessageReplyMarkup", payload)

    def _edit(self, method: str, payload: dict) -> dict | None:
        try:
            return self._post(method, payload)
        except urllib.error.HTTPError as err:
            if err.code == 400 and "not modified" in _error_body(err):
                return None
            raise

    def delete_message(self, chat_id, message_id) -> bool:
        """Delete a message; False when Telegram answers 400 (already gone, or older than
        the 48 hours a bot may delete within). Any other failure raises."""
        try:
            self._post("deleteMessage", {"chat_id": chat_id, "message_id": message_id})
        except urllib.error.HTTPError as err:
            if err.code == 400:
                return False
            raise
        return True

    def create_forum_topic(self, chat_id, name) -> int:
        """Make a topic in a chat and answer its `message_thread_id`; ValueError when the
        answer carries no integer id."""
        result = self._post("createForumTopic", {"chat_id": chat_id, "name": name})
        topic_id = result.get("message_thread_id") if isinstance(result, dict) else None
        if not isinstance(topic_id, int) or isinstance(topic_id, bool):
            raise ValueError("createForumTopic answered no topic id")  # noqa: TRY004
        return topic_id

    def delete_forum_topic(self, chat_id, topic_id) -> bool:
        """Delete a topic with its messages; False when Telegram answers 400 (already gone,
        or topics are off). Any other failure raises."""
        try:
            self._post("deleteForumTopic", {"chat_id": chat_id, "message_thread_id": topic_id})
        except urllib.error.HTTPError as err:
            if err.code == 400:
                return False
            raise
        return True

    def set_my_commands(self, commands, chat_id) -> None:
        """The command menu of one chat: `commands` is `(command, description)` pairs."""
        self._post("setMyCommands", {
            "commands": [{"command": name, "description": text} for name, text in commands],
            "scope": {"type": "chat", "chat_id": chat_id},
        })

    def get_me(self) -> dict:
        """The bot this token belongs to: `{id, is_bot, username, ...}`."""
        return self._post("getMe", {})

    def get_chat(self, chat_id) -> dict:
        """One chat as Telegram describes it: `{id, type, first_name, last_name, username}`."""
        return self._post("getChat", {"chat_id": chat_id})

    def answer_callback(self, callback_id, text=None) -> None:
        """Close out a tapped button. Telegram spins the button until this
        lands, so it is sent on every path, including refusals."""
        payload = {"callback_query_id": callback_id}
        if text:
            payload["text"] = text
        self._post("answerCallbackQuery", payload)

    def get_updates(self, offset: int | None, timeout: int = 50) -> list[dict]:
        url = f"{API_BASE}/bot{self.token}/getUpdates?timeout={timeout}"
        if offset is not None:
            url += f"&offset={offset}"
        req = urllib.request.Request(url, method="GET")
        with urllib.request.urlopen(req, timeout=timeout + 10) as resp:
            payload = json.loads(resp.read().decode("utf-8"))
        return payload.get("result", [])


class TopicSender:
    """A client whose sends land in one topic. When Telegram says the topic is gone the send
    is made once more without it, to the main chat, so a notice is never lost. Every other
    attribute is the wrapped client's."""

    def __init__(self, tg, topic_id):
        self.inner = tg
        self.topic_id = topic_id

    def send_message(self, chat_id, text, **kw):
        try:
            return self.inner.send_message(
                chat_id, text, message_thread_id=self.topic_id, **kw)
        except urllib.error.HTTPError as err:
            if not topic_gone(err):
                raise
        return self.inner.send_message(chat_id, text, **kw)

    def send_rich_message(self, chat_id, html, **kw):
        """The same for a rich send."""
        try:
            return self.inner.send_rich_message(
                chat_id, html, message_thread_id=self.topic_id, **kw)
        except urllib.error.HTTPError as err:
            if not topic_gone(err):
                raise
        return self.inner.send_rich_message(chat_id, html, **kw)

    def __getattr__(self, name):
        return getattr(self.inner, name)


def unwrap(tg):
    """The raw client behind a TopicSender, else `tg` itself."""
    return tg.inner if isinstance(tg, TopicSender) else tg
