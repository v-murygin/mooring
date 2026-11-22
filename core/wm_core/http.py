"""The router and the stdlib server: one `dispatch` for the server and for tests."""

import json
import logging
import re
import select
import socket
import uuid
from collections import namedtuple
from collections.abc import Callable, Sequence
from dataclasses import dataclass, field
from datetime import UTC, datetime
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from urllib.parse import parse_qs, urlsplit

from . import auth, db

log = logging.getLogger("wm-core")

MAX_BODY_BYTES = 1 << 20

Route = namedtuple("Route", ["method", "pattern", "scope", "handler"])


@dataclass
class Ctx:
    conn: object
    principal: auth.Principal
    body: dict
    query: dict[str, str]
    params: dict[str, str]
    now: datetime
    client_gone: Callable[[], bool] = field(default=lambda: False)


class HttpError(Exception):
    def __init__(self, status: int, detail: str):
        super().__init__(f"{status} {detail}")
        self.status = status
        self.detail = detail


def utcnow() -> datetime:
    return datetime.now(UTC)


# Postgres ids are int4; a path id past it would make the driver raise instead of matching
# nothing.
_ID_MAX = 2**31 - 1


def path_id(value: str) -> int:
    """A digits-only path id as an int; 404 for one no row can have."""
    number = int(value)
    if number > _ID_MAX:
        raise HttpError(404, "not found")
    return number


def _has_nul(value) -> bool:
    if isinstance(value, str):
        return "\x00" in value
    if isinstance(value, dict):
        return any(_has_nul(k) or _has_nul(v) for k, v in value.items())
    if isinstance(value, list):
        return any(_has_nul(v) for v in value)
    return False


# `/model` and `/effort` as the first word of a prompt: Claude Code runs them and saves the Mac's
# default model or effort (spike S2). Every prompt and resume message goes through this check.
_SAVES_DEFAULT = re.compile(r"/(model|effort)(\s|$)", re.IGNORECASE)
MODEL_COMMAND = ("Change the model with the model chip - /model and /effort would change the "
                 "Mac's default")


def refuse_model_command(text: str | None) -> None:
    """400 for a prompt that opens with `/model` or `/effort`, in any case, once trimmed of
    any Unicode whitespace."""
    if text is not None and _SAVES_DEFAULT.match(text.strip()):
        raise HttpError(400, MODEL_COMMAND)


def refuse_nul(body: dict) -> None:
    """400 for a NUL byte anywhere in a body: Postgres refuses one in text and jsonb, which
    would otherwise surface as a 500. A route that must reject one item of a batch and keep
    the rest checks per item instead."""
    for name in sorted(body):
        if _has_nul(name) or _has_nul(body[name]):
            raise HttpError(400, f"{name} must not contain a NUL byte")


def to_json(value):
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, uuid.UUID):
        return str(value)
    if isinstance(value, dict):
        return {k: to_json(v) for k, v in value.items()}
    if isinstance(value, list | tuple):
        return [to_json(v) for v in value]
    return value


def dispatch(
    conn,
    routes: Sequence[Route],
    method: str,
    path: str,
    authorization: str | None,
    raw_body: bytes,
    *,
    client_gone: Callable[[], bool] | None = None,
) -> tuple[int, dict]:
    """Route one request. Order is deliberate: a path matching nothing is 401 for an
    anonymous caller and 404 for an authenticated one, so a probe cannot map the surface;
    credentials are checked before the body is parsed."""
    split = urlsplit(path)
    query = {k: v[0] for k, v in parse_qs(split.query).items()}
    matched = None
    for route in routes:
        if route.method != method:
            continue
        found = route.pattern.fullmatch(split.path)
        if found:
            matched = (route, found)
            break
    try:
        if matched is None:
            if auth.resolve(conn, authorization) is None:
                return 401, {"detail": "unauthorized"}
            return 404, {"detail": "not found"}
        route, found = matched
        if route.scope == "public":
            principal = auth.PUBLIC
        else:
            principal = auth.resolve(conn, authorization)
            if principal is None:
                return 401, {"detail": "unauthorized"}
            if route.scope not in principal.scopes:
                return 403, {"detail": f"{route.scope} scope required"}
        try:
            body = json.loads(raw_body) if raw_body else {}
        except ValueError:
            return 400, {"detail": "invalid JSON"}
        if not isinstance(body, dict):
            return 400, {"detail": "invalid JSON"}
        ctx = Ctx(
            conn, principal, body, query, found.groupdict(), utcnow(),
            client_gone or (lambda: False),
        )
        status, payload = route.handler(ctx)
        conn.commit()
        return status, payload
    except HttpError as err:
        conn.rollback()
        return err.status, {"detail": err.detail}
    except Exception as exc:  # noqa: BLE001 - one handler must never take the server down
        conn.rollback()
        log.error("handler failed on %s: %s", matched[0].pattern.pattern if matched else path,
                  type(exc).__name__)
        return 500, {"detail": "internal"}


def _make_handler(routes: list[Route]):
    class Handler(BaseHTTPRequestHandler):
        protocol_version = "HTTP/1.1"

        def log_message(self, *args):
            pass

        def _client_gone(self) -> bool:
            try:
                readable, _, _ = select.select([self.connection], [], [], 0)
                if not readable:
                    return False
                return self.connection.recv(1, socket.MSG_PEEK) == b""
            except OSError:
                return True

        def _send(self, status: int, obj: dict):
            if status in (204, 304):
                # These answers have no body (RFC 9110 15.3.5, 15.4.5); bytes after the
                # headers would be read as the start of the next answer on keep-alive.
                self.send_response(status)
                if self.close_connection:
                    self.send_header("Connection", "close")
                self.end_headers()
                return
            try:
                payload = json.dumps(to_json(obj)).encode()
            except (TypeError, ValueError):
                status, payload = 500, b'{"detail": "internal"}'
            self.send_response(status)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(payload)))
            if self.close_connection:
                self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(payload)

        def _read_body(self) -> bytes | None:
            """The body, or None after answering 400/411/413 (the connection is then closed)."""
            if "Transfer-Encoding" in self.headers:
                # Only Content-Length bodies are read. Chunk bytes left unread would be
                # parsed as the next request on this keep-alive connection.
                self.close_connection = True
                self._send(411, {"detail": "length required"})
                return None
            try:
                length = int(self.headers.get("Content-Length", "0") or "0")
            except ValueError:
                length = -1
            if length < 0:
                self.close_connection = True
                self._send(400, {"detail": "invalid JSON"})
                return None
            if length > MAX_BODY_BYTES:
                self.close_connection = True
                self._send(413, {"detail": "body too large"})
                return None
            return self.rfile.read(length) if length else b""

        def _handle(self, method: str):
            # The body is always taken off the socket first: with keep-alive, bytes left
            # over from an early answer would be parsed as the next request line.
            raw = self._read_body()
            if raw is None:
                return
            try:
                conn = db.connect()
            except Exception:  # noqa: BLE001 - any connect failure is "db down"
                return self._send(503, {"ok": False, "db": "down"})
            try:
                status, payload = dispatch(
                    conn, routes, method, self.path, self.headers.get("Authorization"), raw,
                    client_gone=self._client_gone,
                )
            finally:
                conn.close()
            self._send(status, payload)

        def do_GET(self):
            self._handle("GET")

        def do_POST(self):
            self._handle("POST")

        def do_PUT(self):
            self._handle("PUT")

        def do_PATCH(self):
            self._handle("PATCH")

        def do_DELETE(self):
            self._handle("DELETE")

    return Handler


def make_server(host: str, port: int, routes: list[Route]) -> ThreadingHTTPServer:
    return ThreadingHTTPServer((host, port), _make_handler(routes))
