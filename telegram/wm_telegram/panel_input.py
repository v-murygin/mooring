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

Nothing here logs or raises, so the bearer can reach no log line or traceback.
"""

import http.client
import json
import urllib.error
import urllib.request

_CONFLICT_REASONS = ("panel_typing", "dialog_open", "dialog_changed")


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
        except (urllib.error.URLError, TimeoutError, OSError, ValueError,
                http.client.HTTPException):
            return "unreachable"
