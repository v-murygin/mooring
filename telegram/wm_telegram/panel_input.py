"""panel_input.py - the client of the panel's internal session routes.

Stdlib only. `POST <base>/internal/sessions/<id>/prompt|decide|interrupt` answer one result word,
never an exception: "sent" once the agent acked; a 409's `reason` ("stale" for a request the
agent no longer holds, "busy" for a turn that cannot take the prompt, or Claude not yet
initialized; a prompt's "stale" is "prompt_stale": the agent stopped before it got the line); a 400
with the agent's reason `bad_decision`, `too_long`, `bad_frame` or `model_command` is "rejected"
(the agent did not accept it, sending it again fails again; a prompt's `model_command` is its
own word); 503 "offline"; 404
"not_platform" (an external session is answered only where it runs); 502 "core_unreachable";
anything else "unreachable" (the panel did not answer usefully, which is not the Mac being
offline). `history` reads the machine's past conversations. Nothing here logs or raises, so the
bearer reaches no log line.
"""

import http.client
import json
import urllib.error
import urllib.request

_CONFLICT_REASONS = ("stale", "busy")
# The agent's own reasons for a frame it did not take: the Mac is up, and asking again fails.
_REJECTED_REASONS = ("bad_decision", "too_long", "bad_frame", "model_command")
_UNREACHABLE = (urllib.error.URLError, TimeoutError, OSError, ValueError,
                http.client.HTTPException)
_HISTORY_KEYS = ("agent", "cwd", "title", "last_at", "account")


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

    def prompt(self, session_id: int, text: str) -> str:
        """Send `text` to the session's agent as its next prompt."""
        return self._post(session_id, "prompt", {"text": text})

    def decide(self, session_id: int, request_id: str, decision: str | None = None,
               answers: dict | None = None) -> str:
        """Answer the agent's request `request_id` with a `decision` or with `answers`, the two
        forms core's answer route returns."""
        if (decision is None) == (answers is None):
            raise ValueError("decide takes a decision or answers")
        body = {"request_id": request_id}
        body.update({"decision": decision} if decision is not None else {"answers": answers})
        return self._post(session_id, "decide", body)

    def interrupt(self, session_id: int) -> str:
        """Interrupt the session's running turn."""
        return self._post(session_id, "interrupt", None)

    def _post(self, session_id: int, route: str, body: dict | None) -> str:
        data = None if body is None else json.dumps(body).encode("utf-8")
        headers = {"Authorization": f"Bearer {self.token}"}
        if data is not None:
            headers["Content-Type"] = "application/json"
        try:
            # Built inside the try: an unset base URL makes Request raise ValueError,
            # which is a panel we cannot reach.
            request = urllib.request.Request(
                f"{self.base_url}/internal/sessions/{session_id}/{route}",
                data=data, headers=headers, method="POST",
            )
            with urllib.request.urlopen(request, timeout=self.timeout) as response:
                response.read()
                return "sent" if response.status == 200 else "unreachable"
        except urllib.error.HTTPError as err:  # subclass of URLError - first
            if err.code == 409:
                reason = _reason_of(err)
                if reason == "stale" and route == "prompt":
                    return "prompt_stale"   # the line never reached the agent, not a closed request
                return reason if reason in _CONFLICT_REASONS else "unreachable"
            if err.code == 400:
                reason = _reason_of(err)
                if route == "prompt" and reason == "model_command":
                    return "model_command"
                if reason in _REJECTED_REASONS:
                    return "rejected"
                return "unreachable"
            if err.code == 503:
                return "offline"
            if err.code == 404:
                return "not_platform"
            if err.code == 502 and _reason_of(err) == "core_unreachable":
                return "core_unreachable"
            return "unreachable"
        except _UNREACHABLE:
            return "unreachable"

    def history(self, machine_id: int) -> tuple[str, list | None]:
        """The machine's past conversations, newest first: `("ok", [{agent_session_id, agent, cwd,
        title, last_at, account}])` (`account` is a Codex conversation's account id, else None),
        else `("offline" | "timeout" | "unreachable", None)`."""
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
    return isinstance(item, dict) and isinstance(item.get("agent_session_id"), str)


def _history_item(item: dict) -> dict:
    """Only the six fields, a wrong-typed one as None: the screens render nothing else. `account`
    is an int, the rest are strings."""
    out = {"agent_session_id": item["agent_session_id"]}
    for key in _HISTORY_KEYS:
        value = item.get(key)
        if key == "account":
            out[key] = value if isinstance(value, int) and not isinstance(value, bool) else None
        else:
            out[key] = value if isinstance(value, str) and value else None
    return out
