"""`wm agent`: the daemon built from its parts, and the process that runs it.

`main` asks the crash-loop fuse before anything else, so the agent's own modules are
imported inside `build`: an import failure raises out of `main` with a non-zero exit
AFTER the fuse counted the start, and launchd's restarts of a broken install end at
the fuse instead of going on for good.
"""
from __future__ import annotations

import argparse
import logging
import logging.handlers
import os
import signal
import sys
import threading
import time
import urllib.parse
from collections.abc import Callable
from typing import TYPE_CHECKING

from wm_agent import fuse, paths
from wm_agent.config import AgentConfig, Credentials, load_config, load_credentials

if TYPE_CHECKING:
    from wm_agent.channel import Channel
    from wm_agent.daemon import Daemon, Timings
    from wm_agent.session_map import SessionMap
    from wm_agent.tmux import PaneInfo

log = logging.getLogger("wm.assemble")

# How long `build` waits for a readable tmux before it builds an empty session map: an
# empty map turns every platform session's events into external ones.
PANES_RETRY_SECONDS = 1.0
PANES_WAIT_SECONDS = 30.0
# How long the channel's loop, the terminal stream and the chat loop may each go
# without progress.
CHANNEL_BOUND_SECONDS = 90.0
TERMINAL_BOUND_SECONDS = 30.0
CHAT_BOUND_SECONDS = 90.0
TERMINAL_FRAMES = ("keys", "resize", "attach")
CHAT_FRAMES = ("chat-attach", "chat-detach", "history-list")
QUERY_FRAMES = ("query",)
MODE_FRAMES = ("mode",)
UPLOAD_FRAMES = ("upload-begin", "upload-chunk", "upload-end")
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUPS = 3
NOT_PAIRED = "not paired - run tether pair"

_WS_SCHEMES = {"https": "wss", "http": "ws"}


def panel_ws_url(server: str) -> str:
    """The panel's agent socket on the server's host: `https://h` -> `wss://h/ws/agent`,
    `http://127.0.0.1:p` -> `ws://127.0.0.1:p/ws/agent`."""
    parts = urllib.parse.urlsplit(server.rstrip("/"))
    scheme = _WS_SCHEMES.get(parts.scheme)
    if scheme is None or not parts.netloc:
        raise ValueError(f"not an http(s) server URL: {server!r}")
    return urllib.parse.urlunsplit((scheme, parts.netloc, "/ws/agent", "", ""))


def _first_panes(list_panes: Callable[[], list[PaneInfo] | None],
                 sleep: Callable[[float], None] = time.sleep,
                 monotonic: Callable[[], float] = time.monotonic) -> list[PaneInfo]:
    deadline = monotonic() + PANES_WAIT_SECONDS
    while True:
        panes = list_panes()
        if panes is not None:
            return panes
        if monotonic() >= deadline:
            log.warning("tmux unreadable for %.0f s at start; the session map starts empty",
                        PANES_WAIT_SECONDS)
            return []
        sleep(PANES_RETRY_SECONDS)


def _rebuild(session_map: SessionMap, list_panes: Callable[[], list[PaneInfo] | None]) -> None:
    from datetime import UTC, datetime

    panes = _first_panes(list_panes)
    session_map.rebuild(panes, datetime.now(UTC))
    log.info("session map rebuilt with %d pane(s)", len(panes))


def run_channel(channel: Channel) -> Callable[[threading.Event, Callable[[], None]], None]:
    """The channel as an extra daemon thread: its progress is reported by the channel's
    own loop (`Channel.on_progress`), so a loop stuck anywhere stops the alive file."""

    def run(stop: threading.Event, on_progress: Callable[[], None]) -> None:
        channel.on_progress(on_progress)
        channel.start()
        try:
            stop.wait()
        finally:
            channel.stop()

    return run


def on_open(*fns: Callable[[], None]) -> Callable[[], None]:
    """One function for `Channel.on_open` (which keeps one) that calls each of `fns`; one
    that raises is logged and does not stop the others."""

    def run() -> None:
        for fn in fns:
            try:
                fn()
            except Exception:  # each reconnect step stands alone
                log.exception("a channel open step raised")

    return run


def build(config: AgentConfig, creds: Credentials, *, timings: Timings | None = None,
          launcher_pid: int | None = None) -> Daemon:
    from wm_agent import folders, power, prs, startup, tmux
    from wm_agent.attachments import Attachments
    from wm_agent.attribution import Attributor
    from wm_agent.channel import Channel
    from wm_agent.chat import ChatService
    from wm_agent.commands import CommandContext, make_handlers
    from wm_agent.cswap import Cswap, heartbeat_accounts
    from wm_agent.daemon import Components, Daemon, ExtraThread, Timings
    from wm_agent.external import ExternalTracker
    from wm_agent.forwarder import Forwarder
    from wm_agent.http import CoreClient
    from wm_agent.keepawake import KeepAwake
    from wm_agent.lidguard import LidGuard
    from wm_agent.localstatus import LocalStatus
    from wm_agent.modeswitch import ModeSwitch
    from wm_agent.queries import Queries
    from wm_agent.session_map import SessionMap
    from wm_agent.terminal import TerminalService

    status = LocalStatus(creds, config, launcher_pid=launcher_pid)
    status.clear_leftovers()
    client = CoreClient(creds.server, creds.token)
    session_map = SessionMap()
    _rebuild(session_map, tmux.list_panes)
    cswap = Cswap()
    external = ExternalTracker(client)
    attributor = Attributor(client, session_map, external)
    forwarder = Forwarder(client, paths.spool_dir(), paths.offsets_path(), attributor)
    handlers = make_handlers(CommandContext(config, session_map, cswap, paths.spool_dir()))
    channel = Channel(panel_ws_url(creds.server), creds.token)
    terminal = TerminalService(channel, session_map)
    for kind in TERMINAL_FRAMES:
        channel.handle(kind, terminal.on_frame)
    chat = ChatService(channel, session_map, external)
    for kind in CHAT_FRAMES:
        channel.handle(kind, chat.on_frame)
    queries = Queries(channel, config)
    for kind in QUERY_FRAMES:
        channel.handle(kind, queries.on_frame)
    modes = ModeSwitch(channel, session_map, config)
    for kind in MODE_FRAMES:
        channel.handle(kind, modes.on_frame)
    attachments = Attachments(channel, session_map)
    for kind in UPLOAD_FRAMES:
        channel.handle(kind, attachments.on_frame)
    channel.on_open(on_open(chat.on_connect, attachments.on_connect))
    channel.on_state(status.note_panel)
    components = Components(
        client, handlers, tmux.list_panes, session_map, forwarder, external,
        lambda now: startup.check(session_map, now),
        lambda: heartbeat_accounts(cswap),
        lambda: folders.recent_folders(config.roots),
        cswap.version, config,
        [ExtraThread("channel", CHANNEL_BOUND_SECONDS, run_channel(channel)),
         ExtraThread("terminal", TERMINAL_BOUND_SECONDS, terminal.stream_panes),
         ExtraThread("chat", CHAT_BOUND_SECONDS, chat.run)],
        attachments.sweep,
        status,
        KeepAwake(agent_pid=os.getpid()),
        LidGuard(),
        launcher_pid,
        sleep_state=power.sleep_state,
        prs=prs.PrReader().read,
    )
    return Daemon(components, timings=timings or Timings())


def _setup_logging() -> None:
    root = logging.getLogger()
    root.setLevel(logging.INFO)
    form = logging.Formatter("%(asctime)s %(levelname)s %(name)s %(message)s")
    handlers: list[logging.Handler] = [logging.StreamHandler(sys.stderr)]
    try:
        paths.state_dir().mkdir(parents=True, exist_ok=True)
        handlers.append(logging.handlers.RotatingFileHandler(
            paths.state_dir() / "agent.log", maxBytes=LOG_MAX_BYTES, backupCount=LOG_BACKUPS))
    except OSError as error:
        print(f"tether agent: no log file ({type(error).__name__})", file=sys.stderr)
    for handler in handlers:
        handler.setFormatter(form)
        root.addHandler(handler)


def _line_buffered_stdout() -> None:
    """launchd hands stdout a file, which Python block-buffers; a process that never
    exits would hold its lines in memory."""
    reconfigure = getattr(sys.stdout, "reconfigure", None)
    if reconfigure is None:
        return
    try:
        reconfigure(line_buffering=True)
    except (ValueError, OSError):
        pass


def main(argv: list[str]) -> int:
    argparse.ArgumentParser(prog="tether agent").parse_args(argv)
    _setup_logging()
    _line_buffered_stdout()
    crashloop = fuse.crashloop_path()
    if crashloop.exists():
        log.error("%s is present; refusing to start", crashloop)
        return 0
    if not fuse.record_start(time.time()):
        log.error("crash loop detected; stopping (see %s)", crashloop)
        return 0
    creds = load_credentials()
    if creds is None:
        log.error(NOT_PAIRED)
        return 0
    from wm_agent import launcher

    config = load_config()
    daemon = build(config, creds, launcher_pid=launcher.take_pid())
    stop = threading.Event()

    def on_signal(signum, _frame) -> None:
        log.info("signal %s: stopping", signum)
        stop.set()

    signal.signal(signal.SIGTERM, on_signal)
    signal.signal(signal.SIGINT, on_signal)
    log.info("tether agent starting as machine %s", creds.machine_id)
    daemon.run(stop)
    log.info("tether agent stopped")
    return 0
