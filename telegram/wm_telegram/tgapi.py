"""tgapi.py - the Telegram Bot API transport.

Stdlib only. One method per Bot API call the bot makes; every call is one
authenticated POST (getUpdates is a GET) and returns Telegram's `result`.
A failed call raises what urllib raises: HTTPError for an answer, URLError or
OSError for a transport failure. Callers decide what each means.
"""

import html
import json
import urllib.error
import urllib.request

API_BASE = "https://api.telegram.org"


def esc(value) -> str:
    """Escape one interpolated value for parse_mode HTML.

    Telegram rejects the entire message with a 400 if a free-text value carries
    a stray '<' or '&', so every value that reaches a message goes through
    here. None renders as the empty string.
    """
    return html.escape("" if value is None else str(value), quote=False)


def _error_body(err: urllib.error.HTTPError) -> str:
    try:
        return err.read().decode("utf-8", "replace")
    except (OSError, ValueError):
        return ""


class TelegramApi:
    def __init__(self, token: str):
        self.token = token

    def _post(self, method: str, payload: dict):
        url = f"{API_BASE}/bot{self.token}/{method}"
        body = json.dumps(payload).encode("utf-8")
        req = urllib.request.Request(
            url, data=body, headers={"Content-Type": "application/json"}, method="POST"
        )
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8")).get("result")

    def send_message(self, chat_id, text, reply_markup=None, parse_mode="HTML",
                     silent=False, reply_to=None, force_reply=False,
                     link_preview=True) -> dict:
        # reply_to attaches the message to an earlier one. allow_sending_without_reply
        # is on so a deleted original degrades to a plain message rather than a
        # 400 that leaves the owner with silence.
        if force_reply and reply_markup is not None:
            raise ValueError("force_reply and reply_markup are exclusive")
        payload = {"chat_id": chat_id, "text": str(text)}
        if silent:
            payload["disable_notification"] = True
        if not link_preview:
            payload["link_preview_options"] = {"is_disabled": True}
        if parse_mode:
            payload["parse_mode"] = parse_mode
        if force_reply:
            payload["reply_markup"] = {"force_reply": True}
        elif reply_markup is not None:
            payload["reply_markup"] = reply_markup
        if reply_to is not None:
            payload["reply_parameters"] = {
                "message_id": reply_to, "allow_sending_without_reply": True,
            }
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
