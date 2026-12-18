"""The Mooring Panel: SPA, browser API shim and sockets."""
import asyncio
import contextlib
import logging
from pathlib import Path

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import FileResponse, JSONResponse
from fastapi.staticfiles import StaticFiles

from wm_panel import access, config, internal, presence, push, shim, telegram_shim, upstream, ws

log = logging.getLogger("wm-panel")

WEB_DIR = Path("web/dist")


@contextlib.asynccontextmanager
async def _lifespan(app: FastAPI):
    """The presence reporter runs beside the app, on its loop, and so does the push sender, only
    when both VAPID keys are set."""
    stop = asyncio.Event()
    tasks = [asyncio.create_task(presence.PresenceReporter(upstream.call).run(stop))]
    keys = push.keys_from_config()
    if keys is not None:
        tasks.append(asyncio.create_task(
            push.PushSender(upstream.call, push.http_post, keys).run(stop)))
    try:
        yield
    finally:
        stop.set()
        await asyncio.gather(*tasks)


def create_app(web_dir: Path = WEB_DIR) -> FastAPI:
    # debug=False is load-bearing: Starlette's debug page renders local
    # variables, and the local in the frame that raises can be the headers dict
    # carrying core's bearer token.
    app = FastAPI(debug=False, docs_url=None, redoc_url=None, openapi_url=None,
                  lifespan=_lifespan)
    access.install(app)
    app.include_router(shim.router)
    app.include_router(telegram_shim.router)
    app.include_router(ws.router)

    @app.exception_handler(upstream.UpstreamDown)
    def _down(request: Request, exc: upstream.UpstreamDown):
        return JSONResponse({"detail": "core unreachable"}, status_code=502)

    @app.exception_handler(upstream.UpstreamMisconfigured)
    def _misconfigured(request: Request, exc: upstream.UpstreamMisconfigured):
        # Never an empty list: a 401 upstream is a successful HTTP exchange.
        log.error("upstream rejected the panel token")
        return JSONResponse({"detail": "panel misconfigured"}, status_code=503)

    @app.exception_handler(Exception)
    def _internal(request: Request, exc: Exception):
        log.exception("unhandled error on %s %s", request.method, request.url.path)
        return JSONResponse({"detail": "internal"}, status_code=500)

    @app.get("/healthz")
    def healthz():
        # Process liveness only: proxying core here would let every core
        # redeploy mark the panel unhealthy.
        return JSONResponse({"ok": True})

    # Enumerated, never a {path:path} catch-all: a catch-all serving index.html
    # answers 200 for /.env and /.git/config. tests/test_main.py compares this
    # list with the routes in web/src/App.tsx.
    index = web_dir / "index.html"

    @app.get("/")
    @app.get("/sessions/{session_id}")
    @app.get("/new")
    @app.get("/machines")
    @app.get("/machines/{machine_id}/shell")
    @app.get("/schedules")
    @app.get("/schedules/new")
    @app.get("/schedules/{schedule_id}")
    @app.get("/health")
    @app.get("/settings")
    def spa(session_id: str | None = None, schedule_id: str | None = None,
            machine_id: str | None = None):
        return FileResponse(index)

    # The manifest is fetched with credentials (crossorigin="use-credentials" in
    # index.html) because it sits behind Access like every other path. A browser
    # only treats it as a web app manifest by this media type.
    @app.get("/manifest.webmanifest")
    def manifest():
        return FileResponse(
            web_dir / "manifest.webmanifest", media_type="application/manifest+json"
        )

    # The service worker (push and notification clicks only; it has no fetch handler). Never
    # cached, so a new build's worker is picked up, and allowed to control the whole origin.
    @app.get("/sw.js")
    def service_worker():
        path = web_dir / "sw.js"
        if not path.is_file():
            return JSONResponse({"detail": "Not Found"}, status_code=404)
        return FileResponse(path, media_type="application/javascript", headers={
            "Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})

    if (web_dir / "assets").is_dir():
        app.mount("/assets", StaticFiles(directory=web_dir / "assets"), name="assets")
    return app


app = create_app()


async def _serve() -> None:
    servers = [
        uvicorn.Server(uvicorn.Config(app, host="0.0.0.0", port=config.PANEL_PORT)),
        uvicorn.Server(
            uvicorn.Config(internal.internal_app, host="0.0.0.0", port=config.INTERNAL_PORT)
        ),
    ]
    await asyncio.gather(*(server.serve() for server in servers))


def _configure_logging() -> None:
    logging.basicConfig(level=logging.INFO)
    # httpx logs every request at INFO; the push claim polls every ~2 s.
    for name in ("httpx", "httpcore"):
        logging.getLogger(name).setLevel(logging.WARNING)


def main() -> None:
    _configure_logging()
    asyncio.run(_serve())


if __name__ == "__main__":
    main()
