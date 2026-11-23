"""main.py - telegram entrypoint: env validation, worker threads, shutdown.

Three workers: the poll loop (updates from the linked chats), the delivery loop (core's outbox)
and the config loop, which follows the bot and the chats the owner sets up in the panel. A
watchdog exits nonzero the moment a worker thread dies, and touches HEARTBEAT_PATH while every
worker keeps turning, a bot or none; the image's HEALTHCHECK reads that file's age. No database.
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
from .holder import BotHolder, Follower
from .link import LinkedChats
from .panel_input import PanelInput

REQUIRED_ENV = (
    "WM_CORE_URL",
    "WM_TELEGRAM_TOKEN",
    "WM_PANEL_INTERNAL_URL",
    "WM_PANEL_PUBLIC_URL",
)
# Optional: they seed the bot of an install that never saved one in the panel.
ENV_TOKEN = "WM_TELEGRAM_BOT_TOKEN"
ENV_CHAT = "WM_TELEGRAM_CHAT_ID"

# Read by the HEALTHCHECK in telegram/Dockerfile: it fails once this is older than 60 s.
HEARTBEAT_PATH = "/tmp/wm-telegram.alive"
# Longer than any one loop turn: a 60 s long poll and its handlers, or a send's retry_after.
STALE_SECONDS = 300

log = logging.getLogger("wm-telegram")


def missing_env(environ):
    return [key for key in REQUIRED_ENV if not environ.get(key)]


def env_pair(environ, log=log.warning) -> tuple[str, int] | None:
    """The env's bot token and chat id when both are set, without surrounding whitespace, else
    None; one line when only one of them is set. Raises ValueError for a chat id that is no
    integer."""
    token, chat = (environ.get(ENV_TOKEN) or "").strip(), (environ.get(ENV_CHAT) or "").strip()
    if not token or not chat:
        if token or chat:
            log(f"only one of {ENV_TOKEN} and {ENV_CHAT} is set: both are ignored")
        return None
    return token, int(chat)


def workers_fresh(beats: dict, names, now: float) -> bool:
    """Whether every worker in `names` turned its loop within STALE_SECONDS of `now`."""
    return all(name in beats and now - beats[name] <= STALE_SECONDS for name in names)


def turning(beats: dict, name: str, stop_event):
    """A worker's should_stop: each loop calls it once a turn, so the call is its beat."""
    beats[name] = time.monotonic()

    def should_stop():
        beats[name] = time.monotonic()
        return stop_event.is_set()

    return should_stop


# Waits between failed menu registrations: these, then RETRY_EVERY_SECONDS for good.
RETRY_DELAYS = (5, 30)
RETRY_EVERY_SECONDS = 300


def register_commands(tg, chat_id: int, log=log.info) -> bool:
    """One attempt at the command menu of one chat; whether it succeeded. A failure is logged
    (its type only: the URL holds the token)."""
    try:
        tg.set_my_commands(bot.COMMANDS, chat_id)
    except (urllib.error.URLError, OSError, ValueError, http.client.HTTPException) as err:
        log(f"telegram setMyCommands failed: {type(err).__name__}")
        return False
    return True


def register_commands_until_ok(
    holder, linked, chat_id: int, stop_event, log=log.info, delays=RETRY_DELAYS,
    every=RETRY_EVERY_SECONDS,
) -> None:
    """Register the chat's menu through the holder's bot, retrying with backoff until it
    succeeds once, `stop_event` is set or the chat is no longer linked; with no bot yet an
    attempt waits its turn. Runs off the delivery and polling threads, so a dead network never
    blocks them."""
    waits = iter(delays)
    while not stop_event.is_set() and linked.contains(chat_id, refresh=False):
        tg = holder.client()
        if tg is not None and register_commands(tg, chat_id, log):
            return
        if stop_event.wait(next(waits, every)):
            return


def supervise(threads, beats: dict, stop_event, heartbeat_path: str, sleep=time.sleep) -> int:
    """Watch the workers until `stop_event`: 1 when one died, else 0. The heartbeat file is
    touched while every worker turns."""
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
                pathlib.Path(heartbeat_path).touch()
            except OSError:  # an untouched file is the unhealthy signal itself
                pass
        sleep(1)
    return 0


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
        env = env_pair(os.environ)
    except ValueError:
        print(f"{ENV_CHAT} must be an integer, got: {os.environ[ENV_CHAT]!r}", file=sys.stderr)
        return 1

    stop_event = threading.Event()
    beats = {}

    # One client of each kind for every worker: they hold no connection and no state, so the
    # threads share them without coordinating. The bot itself comes from the holder.
    core = Core(os.environ["WM_CORE_URL"], os.environ["WM_TELEGRAM_TOKEN"])
    holder = BotHolder()

    def new_chat(chat_id):
        threading.Thread(target=register_commands_until_ok,
                         args=(holder, linked, chat_id, stop_event, log.info),
                         name="commands", daemon=True).start()

    linked = LinkedChats(core, on_new=new_chat)
    follower = Follower(core, holder, linked, env=env, log=log.info)
    ctx = bot.BotContext(
        core,
        None,
        0,
        PanelInput(os.environ["WM_PANEL_INTERNAL_URL"], os.environ["WM_TELEGRAM_TOKEN"]),
        os.environ["WM_PANEL_PUBLIC_URL"],
    )

    # The two directions of the chats and the loop that follows the panel, one thread each,
    # sharing the stop flag and watched below.
    threads = [
        threading.Thread(
            target=bot.poll_loop,
            args=(ctx, holder, linked, turning(beats, "telegram", stop_event)),
            kwargs={"log": log.info},
            name="telegram",
            daemon=True,
        ),
        threading.Thread(
            target=delivery.delivery_loop,
            args=(core, holder, turning(beats, "delivery", stop_event)),
            kwargs={"log": log.info},
            name="delivery",
            daemon=True,
        ),
        threading.Thread(
            target=follower.run,
            args=(turning(beats, "config", stop_event), stop_event.wait),
            name="config",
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
    code = supervise(threads, beats, stop_event, HEARTBEAT_PATH)
    if code == 0:
        log.info("wm-telegram stopped")
    return code


if __name__ == "__main__":
    sys.exit(main())
