"""wm-core entrypoint: env validation, schema apply with a boot retry, then the API server
and the scheduler in threads. SIGTERM/SIGINT stop both cleanly. One log line per event to
stdout; secrets are never logged."""

import logging
import os
import signal
import sys
import threading
import time
import urllib.parse

from . import api, db, http, scheduler

REQUIRED_ENV = ("WM_DATABASE_URL", "WM_PANEL_TOKEN", "WM_TELEGRAM_TOKEN")

log = logging.getLogger("wm-core")


def missing_env(environ) -> list[str]:
    return [key for key in REQUIRED_ENV if not environ.get(key)]


def _dsn_secrets(dsn: str) -> list[str]:
    """Strings that must never reach a log: the DSN and its password, raw and decoded."""
    if not dsn:
        return []
    found = [dsn]
    try:
        pw = urllib.parse.urlsplit(dsn).password
    except ValueError:
        pw = None
    if pw:
        found.append(pw)
        decoded = urllib.parse.unquote(pw)
        if decoded != pw:
            found.append(decoded)
    return found


def _safe_exc(err: BaseException) -> str:
    """Render an exception with the DSN and its password scrubbed: a malformed conninfo can
    make the driver embed the whole connection string in its message."""
    msg = str(err)
    for secret in _dsn_secrets(os.environ.get("WM_DATABASE_URL", "")):
        msg = msg.replace(secret, "***")
    return f"{type(err).__name__}: {msg[:200]}"


def apply_schema_with_retry(attempts: int = 10, delay: float = 3, sleep_fn=time.sleep) -> bool:
    last_err = None
    for i in range(attempts):
        try:
            with db.connect() as conn:
                db.apply_schema(conn)
            return True
        except Exception as err:  # noqa: BLE001 - any failure is retried, then logged scrubbed
            last_err = err
            log.info("schema apply attempt %d/%d failed: %s", i + 1, attempts, _safe_exc(err))
            if i < attempts - 1:
                sleep_fn(delay)
    log.error("schema apply failed after %d attempts: %s", attempts, _safe_exc(last_err))
    return False


def main() -> int:
    logging.basicConfig(
        level=logging.INFO, format="%(asctime)s %(levelname)s %(message)s", stream=sys.stdout
    )
    missing = missing_env(os.environ)
    if missing:
        print(f"missing required env: {', '.join(missing)}", file=sys.stderr)
        return 1
    if not apply_schema_with_retry():
        return 1

    stop_event = threading.Event()
    server = http.make_server(
        os.environ.get("WM_CORE_HOST", "127.0.0.1"),
        int(os.environ.get("WM_CORE_PORT", "8000")),
        api.ROUTES,
    )
    threads = [
        threading.Thread(target=server.serve_forever, name="api", daemon=True),
        threading.Thread(
            target=scheduler.scheduler_loop,
            args=(stop_event.is_set,),
            kwargs={"log": log.info},
            name="scheduler",
            daemon=True,
        ),
    ]

    def handle_signal(signum, frame):
        log.info("received signal %s, shutting down", signum)
        stop_event.set()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    log.info("wm-core starting: api on %s:%s + scheduler", *server.server_address[:2])
    for thread in threads:
        thread.start()

    code = 0
    while not stop_event.is_set():
        dead = [t.name for t in threads if not t.is_alive()]
        if dead:
            log.error("worker thread(s) exited unexpectedly: %s; exiting for restart",
                      ", ".join(dead))
            code = 1
            break
        time.sleep(0.5)

    stop_event.set()
    # shutdown() blocks until serve_forever returns, so it must run off the main thread's
    # signal handler; here the main loop has already left it.
    server.shutdown()
    server.server_close()
    log.info("wm-core stopped")
    return code


if __name__ == "__main__":
    sys.exit(main())
