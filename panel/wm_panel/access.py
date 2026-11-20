"""Cloudflare Access verification (stub until the Access task lands)."""
import json

from fastapi import FastAPI, WebSocket


class _Refuse:
    """Pure ASGI middleware: every http request except /healthz is refused.
    Websocket scopes pass to the route, which must call `verify_websocket`."""

    def __init__(self, app):
        self.app = app

    async def __call__(self, scope, receive, send):
        if scope["type"] != "http" or scope["path"] == "/healthz":
            await self.app(scope, receive, send)
            return
        body = json.dumps({"detail": "Access not configured"}).encode()
        await send({"type": "http.response.start", "status": 403,
                    "headers": [(b"content-type", b"application/json"),
                                (b"content-length", str(len(body)).encode())]})
        await send({"type": "http.response.body", "body": body})


def install(app: FastAPI) -> None:
    app.add_middleware(_Refuse)


def verify_websocket(ws: WebSocket) -> bool:
    return False
