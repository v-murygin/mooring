"""Cloudflare Access verification for every browser path and socket.

Access sits in front of the host and adds a signed assertion to each request it
lets through. The panel verifies that assertion itself, so a request that
reaches the container some other way (a Coolify route, a misconfigured Access
application) is refused. Nothing about the assertion is ever logged.
"""
import logging
import threading
import time
from collections.abc import Callable

import httpx
import jwt
from fastapi import FastAPI, Request, WebSocket
from fastapi.responses import JSONResponse
from starlette.concurrency import run_in_threadpool

from wm_panel import config

ASSERTION_HEADER = "cf-access-jwt-assertion"
# /ws/agent authenticates with the machine token; /healthz is the container probe.
EXEMPT_PATHS = frozenset({"/healthz", "/ws/agent"})
STATE_CHANGING = frozenset({"POST", "PUT", "PATCH", "DELETE"})
REFETCH_MIN_SECONDS = 60
LEEWAY_SECONDS = 10

_monotonic = time.monotonic
log = logging.getLogger("wm-panel")


class AccessDenied(Exception):
    pass


def _normalize(team_domain: str) -> str:
    domain = team_domain.strip()
    for scheme in ("https://", "http://"):
        domain = domain.removeprefix(scheme)
    return domain.rstrip("/")


class AccessVerifier:
    def __init__(
        self,
        team_domain: str,
        audience: str,
        fetch_jwks: Callable[[], dict] | None = None,
    ):
        self.team_domain = _normalize(team_domain)
        self.audience = audience
        self._certs_url = f"https://{self.team_domain}/cdn-cgi/access/certs"
        self._fetch_jwks = fetch_jwks or self._fetch_from_access
        self._keys: dict[str, object] = {}
        self._fetched_at: float | None = None
        # Sync routes run in the threadpool, so two threads may verify at once.
        self._lock = threading.Lock()

    def _fetch_from_access(self) -> dict:
        return httpx.get(self._certs_url, timeout=5.0).json()

    def _refetch(self) -> None:
        # The time is recorded before the fetch, so a failing fetch is not
        # retried on every request either.
        self._fetched_at = _monotonic()
        try:
            jwks = self._fetch_jwks()
            keys = {}
            for jwk in jwks["keys"]:
                if jwk.get("kty") == "RSA" and jwk.get("kid"):
                    keys[jwk["kid"]] = jwt.algorithms.RSAAlgorithm.from_jwk(jwk)
        except Exception as exc:
            raise AccessDenied("keys unavailable") from exc
        self._keys = keys

    def _key_for(self, kid: str):
        with self._lock:
            key = self._keys.get(kid)
            if key is not None:
                return key
            if (
                self._fetched_at is None
                or _monotonic() - self._fetched_at >= REFETCH_MIN_SECONDS
            ):
                self._refetch()
            key = self._keys.get(kid)
        if key is None:
            raise AccessDenied("unknown key")
        return key

    def verify(self, assertion: str) -> dict:
        try:
            kid = jwt.get_unverified_header(assertion).get("kid")
        except jwt.PyJWTError as exc:
            raise AccessDenied("malformed") from exc
        if not isinstance(kid, str) or not kid:
            raise AccessDenied("no key id")
        key = self._key_for(kid)
        try:
            return jwt.decode(
                assertion,
                key,
                algorithms=["RS256"],
                audience=self.audience,
                issuer=f"https://{self.team_domain}",
                options={"require": ["exp", "iat", "aud", "iss"]},
                leeway=LEEWAY_SECONDS,
            )
        except jwt.PyJWTError as exc:
            raise AccessDenied("invalid") from exc


_verifier: AccessVerifier | None = None


def configure(
    team_domain: str,
    audience: str,
    fetch_jwks: Callable[[], dict] | None = None,
) -> None:
    """Either value empty leaves no verifier, and every browser path is refused."""
    global _verifier
    if not _normalize(team_domain) or not audience:
        _verifier = None
        log.warning("Cloudflare Access is not configured (WM_ACCESS_TEAM_DOMAIN, WM_ACCESS_AUD): "
                    "every browser path answers 403")
        return
    _verifier = AccessVerifier(team_domain, audience, fetch_jwks)


def _assertion_ok(verifier: AccessVerifier, assertion: str | None) -> bool:
    if not assertion:
        return False
    try:
        verifier.verify(assertion)
    except AccessDenied:
        return False
    return True


def _refuse(detail: str) -> JSONResponse:
    return JSONResponse({"detail": detail}, status_code=403)


def install(app: FastAPI) -> None:
    configure(config.ACCESS_TEAM_DOMAIN, config.ACCESS_AUD)

    # An http middleware never sees a websocket scope: every browser socket
    # route calls verify_websocket itself.
    @app.middleware("http")
    async def require_access(request: Request, call_next):
        if request.url.path in EXEMPT_PATHS:
            return await call_next(request)
        verifier = _verifier
        if verifier is None:
            return _refuse("Access not configured")
        assertion = request.headers.get(ASSERTION_HEADER)
        # A key refetch is a blocking HTTP call: keep it off the event loop.
        if not await run_in_threadpool(_assertion_ok, verifier, assertion):
            return _refuse("access_required")
        # Access cookies ride along on a cross-site form post or fetch, and
        # SameSite is computed on the registrable domain, so every sibling host
        # under it is same-site with this panel. The Origin check is the control.
        if request.method in STATE_CHANGING and request.headers.get("origin") != config.PUBLIC_URL:
            return _refuse("bad_origin")
        return await call_next(request)


def verify_websocket(ws: WebSocket) -> bool:
    """The assertion AND the panel's own Origin. A websocket handshake is not
    subject to the same-origin policy, so any page may open one cross-origin with
    the Access cookie attached. The caller closes with 1008 before `accept()`.
    It can block on a key refetch, so the caller runs it in the threadpool."""
    verifier = _verifier
    if verifier is None:
        return False
    if ws.headers.get("origin") != config.PUBLIC_URL:
        return False
    return _assertion_ok(verifier, ws.headers.get(ASSERTION_HEADER))
