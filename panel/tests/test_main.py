import asyncio
import re
from pathlib import Path

import uvicorn
from fastapi.testclient import TestClient

from wm_panel import access, config, internal, main, presence, push

ROOT = Path(__file__).resolve().parents[1]
_PARAM = re.compile(r"(:\w+|\{[^}]+\})")


def _normalise(path):
    return _PARAM.sub("<p>", path)


def test_spa_routes_serve_index(monkeypatch, web_dir):
    monkeypatch.setattr(access, "install", lambda app: None)
    client = TestClient(main.create_app(web_dir))
    for path in ("/", "/sessions/7", "/new", "/machines", "/schedules", "/schedules/new",
                 "/schedules/3", "/health", "/settings", "/machines/3/shell"):
        r = client.get(path)
        assert r.status_code == 200 and "<html" in r.text
    assert client.get("/.env").status_code == 404


def test_browser_paths_are_refused_until_access_is_configured(web_dir):
    client = TestClient(main.create_app(web_dir))
    for path in ("/", "/sessions/7", "/_api/sessions", "/assets/a.js"):
        r = client.get(path)
        assert r.status_code == 403
        assert r.json() == {"detail": "Access not configured"}


def test_the_manifest_is_served_as_a_web_manifest(monkeypatch, web_dir):
    (web_dir / "manifest.webmanifest").write_text('{"name": "Mooring Panel"}')
    # Behind Access: with no assertion (the verifier is not configured) it is refused.
    refused = TestClient(main.create_app(web_dir)).get("/manifest.webmanifest")
    assert refused.status_code == 403
    monkeypatch.setattr(access, "install", lambda app: None)
    r = TestClient(main.create_app(web_dir)).get("/manifest.webmanifest")
    assert r.status_code == 200
    assert r.headers["content-type"].split(";")[0] == "application/manifest+json"
    assert r.json() == {"name": "Mooring Panel"}


def test_sw_js_served_no_cache(monkeypatch, web_dir):
    (web_dir / "sw.js").write_text("self.addEventListener('push', () => {})")
    # Behind Access like every page.
    assert TestClient(main.create_app(web_dir)).get("/sw.js").status_code == 403
    monkeypatch.setattr(access, "install", lambda app: None)
    r = TestClient(main.create_app(web_dir)).get("/sw.js")
    assert r.status_code == 200 and "addEventListener" in r.text
    assert r.headers["content-type"].split(";")[0] == "application/javascript"
    assert r.headers["cache-control"] == "no-cache"
    assert r.headers["service-worker-allowed"] == "/"
    (web_dir / "sw.js").unlink()
    assert TestClient(main.create_app(web_dir)).get("/sw.js").status_code == 404


def test_the_push_sender_starts_with_the_app_only_with_keys(monkeypatch, web_dir):
    from test_webpush import AS_PRIVATE, AS_PUBLIC
    monkeypatch.setattr(access, "install", lambda app: None)
    started = []

    async def run(self, stop):
        started.append(self)
        await stop.wait()

    monkeypatch.setattr(push.PushSender, "run", run)
    monkeypatch.setattr(config, "VAPID_PUBLIC_KEY", "")
    monkeypatch.setattr(config, "VAPID_PRIVATE_KEY", "")
    with TestClient(main.create_app(web_dir)) as client:
        assert client.get("/healthz").status_code == 200
    assert started == []
    monkeypatch.setattr(config, "VAPID_PUBLIC_KEY", AS_PUBLIC)
    monkeypatch.setattr(config, "VAPID_PRIVATE_KEY", AS_PRIVATE)
    with TestClient(main.create_app(web_dir)) as client:
        assert client.get("/healthz").status_code == 200
    assert len(started) == 1         # and the app's shutdown stopped it: the block returned


def test_the_presence_reporter_starts_with_the_app_without_push_keys(monkeypatch, web_dir):
    monkeypatch.setattr(access, "install", lambda app: None)
    monkeypatch.setattr(config, "VAPID_PUBLIC_KEY", "")
    started = []

    async def run(self, stop):
        started.append(self)
        await stop.wait()

    monkeypatch.setattr(presence.PresenceReporter, "run", run)
    with TestClient(main.create_app(web_dir)) as client:
        assert client.get("/healthz").status_code == 200
    assert len(started) == 1         # and the app's shutdown stopped it: the block returned


def test_healthz_answers(web_dir):
    assert TestClient(main.create_app(web_dir)).get("/healthz").json() == {"ok": True}


def _spa_paths_from_main():
    text = (ROOT / "wm_panel" / "main.py").read_text()
    return {
        _normalise(m)
        for m in re.findall(r'@app\.get\("([^"]+)"\)', text)
        if m not in ("/healthz", "/manifest.webmanifest", "/sw.js")  # not SPA pages
    }


def _routes_from_app_tsx():
    text = (ROOT / "web" / "src" / "App.tsx").read_text()
    return {_normalise(m) for m in re.findall(r'<Route\s+path="([^"]+)"', text)}


def test_spa_routes_match_app_tsx():
    served, rendered = _spa_paths_from_main(), _routes_from_app_tsx()
    assert len(rendered) >= 9 and len(served) >= 9  # the parse found the routes
    assert {"/schedules", "/schedules/new", "/schedules/<p>"} <= served
    assert served == rendered, (
        f"served only: {sorted(served - rendered)}; rendered only: {sorted(rendered - served)}"
    )


def test_the_internal_app_is_its_own_app():
    assert internal.internal_app is not main.app


def test_both_listeners_run_on_one_event_loop(monkeypatch):
    """The relay's ack futures and its agent sockets live on the loop that serves
    them, so the internal route must run on the SAME loop as the public app: on two
    loops a route's `set_result` and `send_text` cross threads and complete only by
    the accident of uvicorn's 0.1 s tick. Whatever shape the launcher takes, every
    server it starts is recorded here, with the loop it serves on."""
    served = []

    async def serve(self, sockets=None):
        self.started = True     # `uvicorn.run` exits 3 for a server that never started
        served.append((self.config.app, self.config.port, asyncio.get_running_loop()))

    monkeypatch.setattr(uvicorn.Server, "serve", serve)
    main.main()
    assert sorted((port, app is internal.internal_app) for app, port, _ in served) == sorted(
        [(config.PANEL_PORT, False), (config.INTERNAL_PORT, True)])
    assert {id(app) for app, _, _ in served} == {id(main.app), id(internal.internal_app)}
    loops = {id(loop) for _, _, loop in served}
    assert len(loops) == 1, "the public and internal listeners run on different event loops"


def test_logging_setup_quiets_httpx():
    import logging

    main._configure_logging()
    assert logging.getLogger("httpx").level == logging.WARNING
    assert logging.getLogger("httpcore").level == logging.WARNING
