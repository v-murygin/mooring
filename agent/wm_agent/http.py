"""The agent's one HTTP client to core: JSON over urllib with a bounded retry."""
import http.client
import json
import logging
import time
import urllib.error
import urllib.request

from wm_agent.channel import backoff_delays

log = logging.getLogger("wm-agent.http")

RETRY_ATTEMPTS = 6


class CoreUnreachable(RuntimeError):
    """Core did not answer within the retry budget. Carries the error type only:
    never the URL (which may sit beside a token in a log) and never a body.

    `maybe_sent` is True when a request went out whole and its answer never came (a
    read timeout, a dropped connection): core may have acted on it. A refused or
    failed connection raises `URLError` before that, and leaves it False."""

    def __init__(self, reason: str, *, maybe_sent: bool = False):
        super().__init__(reason)
        self.maybe_sent = maybe_sent


def _decode(raw: bytes) -> dict:
    try:
        body = json.loads(raw) if raw else {}
    except ValueError:
        return {}
    return body if isinstance(body, dict) else {}


class CoreClient:
    def __init__(self, server: str, token: str | None, timeout: float = 30.0):
        self.server = server.rstrip("/")
        self._token = token
        self.timeout = timeout

    def _once(self, method: str, path: str, body: dict | None, timeout: float) -> tuple[int, dict]:
        headers = {"Content-Type": "application/json", "User-Agent": "workflow-murygin-agent"}
        if self._token:
            headers["Authorization"] = "Bearer " + self._token
        data = json.dumps(body).encode() if body is not None else None
        request = urllib.request.Request(self.server + path, data=data, method=method,
                                         headers=headers)
        try:
            with urllib.request.urlopen(request, timeout=timeout) as response:
                return response.status, _decode(response.read())
        except urllib.error.HTTPError as error:
            try:
                return error.code, _decode(error.read())
            finally:
                error.close()

    def request(self, method: str, path: str, body: dict | None = None, *,
                retry: bool = True, timeout: float | None = None) -> tuple[int, dict]:
        """One call; with `retry`, transport errors and 5xx walk the backoff ladder.

        A 4xx is an answer and is returned at once; without `retry` so is a 5xx."""
        wait = timeout or self.timeout
        attempts = RETRY_ATTEMPTS if retry else 1
        delays = backoff_delays()
        last = "unreachable"
        maybe_sent = False
        for attempt in range(attempts):
            try:
                status, payload = self._once(method, path, body, wait)
            except urllib.error.URLError as error:
                last = type(error).__name__
            except (TimeoutError, OSError, http.client.HTTPException) as error:
                last = type(error).__name__
                maybe_sent = True
            else:
                if status < 500 or not retry:
                    return status, payload
                last = f"HTTP {status}"
            if attempt < attempts - 1:
                time.sleep(next(delays))
        raise CoreUnreachable(last, maybe_sent=maybe_sent)
