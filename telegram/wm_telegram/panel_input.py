"""panel_input.py - the client of the panel's internal input route.

Stdlib only (urllib.request). One call is one `POST <base>/internal/sessions/<id>/input`
with the WM_TELEGRAM_TOKEN bearer, and its answer is one result word, never an
exception: "sent" only after the panel says the agent acked the keys.

The panel's answers: 200 -> sent; 409 -> the body's `reason` (panel_typing,
dialog_open, dialog_changed); 503 -> offline (the Mac's socket is down or never
acked); 404 -> not_typable; 502 `core_unreachable` -> core_unreachable (the panel could
not look the session up in core, so nothing was typed). Anything else - a connection error, a timeout, another
status, a body that does not parse - is "unreachable": the panel itself did not answer
usefully, which is never the same as the Mac being offline.

`history(machine_id)` is `GET <base>/internal/machines/<id>/history`, the machine's past
Claude conversations from its agent: `("ok", items)`, or `("offline" | "timeout" |
"unreachable", None)` for the panel's 503, its 504, and anything else.

Nothing here logs or raises, so the bearer can reach no log line or traceback.
"""

import http.client
import json
import urllib.error
import urllib.request

_CONFLICT_REASONS = ("panel_typing", "dialog_open", "dialog_changed")
_UNREACHABLE = (urllib.error.URLError, TimeoutError, OSError, ValueError,
                http.client.HTTPException)
_HISTORY_KEYS = ("cwd", "title", "last_at")


def _reason_of(error: urllib.error.HTTPError) -> str | None:
    try:
        parsed = json.loads(error.read().decode("utf-8"))
    except (OSError, ValueError):
        return None
    return parsed.get("reason") if isinstance(parsed, dict) else None


class PanelInput:
    """A client of one panel's internal listener."""

    def __init__(self, base_url: str, token: str, timeout: float = 15.0):
        self.base_url = base_url.rstrip("/")
        self.token = token
        self.timeout = timeout

    def send_text(self, session_id: int, text: str) -> str:
        """Type `text` into the session, then Enter; refused while a dialog is open."""
        return self._post(session_id, {"text": text})

    def send_keys(self, session_id: int, keys: str, expect: str | None = None,
                  enter: bool = False) -> str:
        """Send literal key bytes. `expect` is a label the agent checks is on screen
        first; `enter` adds Enter after the keys with no dialog guard (the "Other..."
        free text)."""
        body = {"keys": keys}
        if expect is not None:
            body["expect"] = expect
        if enter:
            body["enter"] = True
        return self._post(session_id, body)

    def _post(self, session_id: int, body: dict) -> str:
        data = json.dumps(body).encode("utf-8")
        headers = {"Authorization": f"Bearer {self.token}", "Content-Type": "application/json"}
        try:
            # Built inside the try: an unset base URL makes Request raise ValueError,
            # which is a panel we cannot reach.
            request = urllib.request.Request(
                f"{self.base_url}/internal/sessions/{session_id}/input",
                data=data, headers=headers, method="POST",
            )
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                response.read()
                return "sent" if response.status == 200 else "unreachable"
        except urllib.error.HTTPError as err:  # subclass of URLError - first
            if err.code == 409:
                reason = _reason_of(err)
                return reason if reason in _CONFLICT_REASONS else "unreachable"
            if err.code == 503:
                return "offline"
            if err.code == 404:
                return "not_typable"
            if err.code == 502 and _reason_of(err) == "core_unreachable":
                return "core_unreachable"
            return "unreachable"
        except _UNREACHABLE:
            return "unreachable"

    def history(self, machine_id: int) -> tuple[str, list | None]:
        """The machine's past conversations, newest first: `("ok", [{claude_session_id, cwd,
        title, last_at}])`, else `("offline" | "timeout" | "unreachable", None)`."""
        headers = {"Authorization": f"Bearer {self.token}"}
        try:
            request = urllib.request.Request(
                f"{self.base_url}/internal/machines/{machine_id}/history", headers=headers)
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                parsed = json.loads(response.read().decode("utf-8"))
        except urllib.error.HTTPError as err:  # subclass of URLError - first
            return {503: "offline", 504: "timeout"}.get(err.code, "unreachable"), None
        except _UNREACHABLE:
            return "unreachable", None
        items = parsed.get("items") if isinstance(parsed, dict) else None
        if not isinstance(items, list):
            return "unreachable", None
        return "ok", [_history_item(item) for item in items if _is_history_item(item)]


def _is_history_item(item) -> bool:
    return isinstance(item, dict) and isinstance(item.get("claude_session_id"), str)


def _history_item(item: dict) -> dict:
    """Only the four fields, a non-string one as None: the screens render nothing else."""
    out = {"claude_session_id": item["claude_session_id"]}
    for key in _HISTORY_KEYS:
        value = item.get(key)
        out[key] = value if isinstance(value, str) and value else None
    return out
