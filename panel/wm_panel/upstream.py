"""The panel's one door to core.

Every upstream request in the panel goes through `call`. core's bearer for the
panel can do what the panel's scope allows, so what the browser may cause is
bounded by the routes that call this, not by the UI.
"""
import httpx

from wm_panel import config

CONNECT_TIMEOUT = 2.0
READ_TIMEOUT = 5.0


class UpstreamDown(Exception):
    """core did not answer."""


class UpstreamMisconfigured(Exception):
    """core answered 401/403. A successful exchange, and a fatal one - it must
    never be mistaken for an empty result."""


_client = httpx.Client(
    timeout=httpx.Timeout(connect=CONNECT_TIMEOUT, read=READ_TIMEOUT,
                          write=READ_TIMEOUT, pool=READ_TIMEOUT)
)


def call(method: str, path: str, body: dict | None = None, *,
         token: str | None = None, read_timeout: float = READ_TIMEOUT) -> tuple[int, object]:
    """`read_timeout` is longer only for a route core itself holds open (a folder list waits
    for the machine)."""
    bearer = config.PANEL_TOKEN if token is None else token
    try:
        resp = _client.request(
            method,
            f"{config.CORE_URL}{path}",
            json=body,
            headers={"Authorization": f"Bearer {bearer}"},
            timeout=httpx.Timeout(connect=CONNECT_TIMEOUT, read=read_timeout,
                                  write=READ_TIMEOUT, pool=READ_TIMEOUT),
        )
    except httpx.HTTPError as exc:
        # Never re-raise the httpx exception itself: its repr can carry the
        # request, and the request carries the Authorization header.
        raise UpstreamDown(type(exc).__name__) from None
    if resp.status_code in (401, 403):
        raise UpstreamMisconfigured(str(resp.status_code))
    try:
        payload = resp.json() if resp.content else None
    except ValueError:
        payload = None
    return resp.status_code, payload
