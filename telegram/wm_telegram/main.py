"""main.py - telegram entrypoint: env validation, worker threads, shutdown.

Exit 1 naming every missing key, an integer WM_TELEGRAM_CHAT_ID, a stop flag on
SIGTERM/SIGINT, and a watchdog that exits nonzero the moment a worker thread
dies so the container is restarted rather than left silently deaf. The same
watchdog touches HEARTBEAT_PATH while every worker keeps turning its loop, and the
image's HEALTHCHECK reads that file's age, not core's health. No database:
core owns the outbox, and this process reaches it only over HTTP.

WM_TELEGRAM_BOT_TOKEN is required here because this process is the only place
in the system that holds it.
"""

import http.client
import logging
import os
import pathlib
import signal
import sys
import threading
import time
import urllib.error

from . import bot, delivery
from .core import Core
from .panel_input import PanelInput
from .tgapi import TelegramApi

REQUIRED_ENV = (
    "WM_TELEGRAM_BOT_TOKEN",
    "WM_TELEGRAM_CHAT_ID",
    "WM_CORE_URL",
    "WM_TELEGRAM_TOKEN",
    "WM_PANEL_INTERNAL_URL",
    "WM_PANEL_PUBLIC_URL",
)

# Read by the HEALTHCHECK in telegram/Dockerfile: it fails once this is older than 60 s.
HEARTBEAT_PATH = "/tmp/wm-telegram.alive"
# Longer than any one loop turn: a 60 s long poll and its handlers, or a send's retry_after.
STALE_SECONDS = 300

log = logging.getLogger("wm-telegram")


def missing_env(environ):
    return [key for key in REQUIRED_ENV if not environ.get(key)]


def workers_fresh(beats: dict, names, now: float) -> bool:
    """Whether every worker in `names` turned its loop within STALE_SECONDS of `now`."""
    return all(name in beats and now - beats[name] <= STALE_SECONDS for name in names)


def bot_id_of(token: str) -> int:
    """The bot's own user id: the numeric prefix of its token (`123456:ABC...`), 0 when the
    token has none (then no message counts as the bot's own)."""
    prefix = token.split(":", 1)[0]
    return int(prefix) if prefix.isascii() and prefix.isdigit() else 0


# Waits between failed menu registrations: these, then RETRY_EVERY_SECONDS for good.
RETRY_DELAYS = (5, 30)
RETRY_EVERY_SECONDS = 300


def register_commands(tg, chat_id: int, log=log.info) -> bool:
    """One attempt at the command menu of the owner's chat; whether it succeeded. A failure
    is logged (its type only: the URL holds the token)."""
    try:
        tg.set_my_commands(bot.COMMANDS, chat_id)
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as err:
        log(f"telegram setMyCommands failed: {type(err).__name__}")
        return False
    return True


def register_commands_until_ok(
    tg, chat_id: int, stop_event, log=log.info, delays=RETRY_DELAYS, every=RETRY_EVERY_SECONDS
) -> None:
    """Register the menu, retrying with backoff until it succeeds once or `stop_event` is set.
    Runs off the delivery and polling threads, so a dead network never blocks them."""
    waits = iter(delays)
    while not stop_event.is_set():
        if register_commands(tg, chat_id, log):
            return
        if stop_event.wait(next(waits, every)):
            return


def main() -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s %(levelname)s %(message)s",
        stream=sys.stdout,
    )
    missing = missing_env(os.environ)
    if missing:
        print(f"missing required env: {', '.join(missing)}", file=sys.stderr)
        return 1
    try:
        chat_id = int(os.environ["WM_TELEGRAM_CHAT_ID"])
    except ValueError:
        print(
            "WM_TELEGRAM_CHAT_ID must be an integer, got: "
            f"{os.environ['WM_TELEGRAM_CHAT_ID']!r}",
            file=sys.stderr,
        )
        return 1

    stop_event = threading.Event()
    beats = {}

    def turning(name):
        """A worker's should_stop: each loop calls it once a turn, so the call is its beat."""
        beats[name] = time.monotonic()

        def should_stop():
            beats[name] = time.monotonic()
            return stop_event.is_set()

        return should_stop

    # One client of each kind for every worker: they hold no connection and no
    # state, so the threads share them without coordinating.
    core = Core(os.environ["WM_CORE_URL"], os.environ["WM_TELEGRAM_TOKEN"])
    tg = TelegramApi(os.environ["WM_TELEGRAM_BOT_TOKEN"])
    ctx = bot.BotContext(
        core,
        tg,
        chat_id,
        PanelInput(os.environ["WM_PANEL_INTERNAL_URL"], os.environ["WM_TELEGRAM_TOKEN"]),
        os.environ["WM_PANEL_PUBLIC_URL"],
        bot_id=bot_id_of(os.environ["WM_TELEGRAM_BOT_TOKEN"]),
    )

    # The two directions of the chat, one thread each, sharing the stop flag and
    # watched below: inbound is the owner's updates, outbound is core's outbox.
    threads = [
        threading.Thread(
            target=bot.poll_loop,
            args=(ctx, turning("telegram")),
            kwargs={"log": log.info},
            name="telegram",
            daemon=True,
        ),
        threading.Thread(
            target=delivery.delivery_loop,
            args=(core, tg, chat_id, turning("delivery")),
            kwargs={"log": log.info},
            name="delivery",
            daemon=True,
        ),
    ]

    def handle_signal(signum, frame):
        log.info("received signal %s, shutting down", signum)
        stop_event.set()

    signal.signal(signal.SIGTERM, handle_signal)
    signal.signal(signal.SIGINT, handle_signal)

    threading.Thread(
        target=register_commands_until_ok,
        args=(tg, chat_id, stop_event, log.info),
        name="commands",
        daemon=True,
    ).start()
    log.info("wm-telegram starting: %s", ", ".join(t.name for t in threads))
    for thread in threads:
        thread.start()

    while not stop_event.is_set():
        dead = [t.name for t in threads if not t.is_alive()]
        if dead and not stop_event.is_set():
            log.error(
                "worker thread(s) exited unexpectedly: %s; exiting nonzero for restart",
                ", ".join(dead),
            )
            return 1
        if workers_fresh(beats, [t.name for t in threads], time.monotonic()):
            try:
                pathlib.Path(HEARTBEAT_PATH).touch()
            except OSError:  # an untouched file is the unhealthy signal itself
                pass
        time.sleep(1)

    log.info("wm-telegram stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
