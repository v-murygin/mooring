"""main.py - telegram entrypoint: env validation, worker threads, shutdown.

Exit 1 naming every missing key, an integer WM_TELEGRAM_CHAT_ID, a stop flag on
SIGTERM/SIGINT, and a watchdog that exits nonzero the moment a worker thread
dies so the container is restarted rather than left silently deaf. No database:
core owns the outbox, and this process reaches it only over HTTP.

WM_TELEGRAM_BOT_TOKEN is required here because this process is the only place
in the system that holds it.
"""

import logging
import os
import signal
import sys
import threading
import time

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

log = logging.getLogger("wm-telegram")


def missing_env(environ):
    return [key for key in REQUIRED_ENV if not environ.get(key)]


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
    )

    # The two directions of the chat, one thread each, sharing the stop flag and
    # watched below: inbound is the owner's updates, outbound is core's outbox.
    threads = [
        threading.Thread(
            target=bot.poll_loop,
            args=(ctx, stop_event.is_set),
            kwargs={"log": log.info},
            name="telegram",
            daemon=True,
        ),
        threading.Thread(
            target=delivery.delivery_loop,
            args=(core, tg, chat_id, stop_event.is_set),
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
        time.sleep(1)

    log.info("wm-telegram stopped")
    return 0


if __name__ == "__main__":
    sys.exit(main())
