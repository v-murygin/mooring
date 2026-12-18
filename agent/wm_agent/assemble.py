"""`wm agent`: the daemon built from its parts, and the process that runs it.

`main` asks the crash-loop fuse before anything else, so the agent's own modules are
imported inside `build`: an import failure raises out of `main` with a non-zero exit
AFTER the fuse counted the start, and launchd's restarts of a broken install end at
the fuse instead of going on for good.
"""
from __future__ import annotations

import argparse
import functools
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
# How long the channel's loop and the chat loop may each go without progress.
CHANNEL_BOUND_SECONDS = 90.0
CHAT_BOUND_SECONDS = 90.0
RUNTIME_BOUND_SECONDS = 30.0
SHELL_BOUND_SECONDS = 30.0
CHAT_FRAMES = ("chat-attach", "chat-detach", "history-list")
QUERY_FRAMES = ("query",)
UPLOAD_FRAMES = ("upload-begin", "upload-chunk", "upload-end")
LOG_MAX_BYTES = 5 * 1024 * 1024
LOG_BACKUPS = 3
NOT_PAIRED = "not paired - run mooring pair"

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
    from wm_agent import (
        agents_probe,
        codex_history,
        folders,
        handoff,
        history,
        power,
        prs,
        startup,
        tmux,
    )
    from wm_agent import shell as shell_mod
    from wm_agent.adapters import registry
    from wm_agent.attachments import Attachments
    from wm_agent.attribution import Attributor
    from wm_agent.channel import Channel
    from wm_agent.chat import ChatService
    from wm_agent.codex_accounts import THREAD_BOUND_SECONDS as CODEX_ACCOUNTS_BOUND
    from wm_agent.codex_accounts import CodexAccounts
    from wm_agent.commands import CommandContext, make_handlers
    from wm_agent.cswap import Cswap, heartbeat_accounts
    from wm_agent.daemon import Components, Daemon, ExtraThread, Timings
    from wm_agent.external import ExternalTracker
    from wm_agent.forwarder import Forwarder
    from wm_agent.http import CoreClient
    from wm_agent.install import launchd_path_env
    from wm_agent.keepawake import KeepAwake
    from wm_agent.lidguard import LidGuard
    from wm_agent.localstatus import LocalStatus
    from wm_agent.queries import Queries
    from wm_agent.runtime import FRAMES, Runtime
    from wm_agent.session_map import SessionMap

    # the owner's ACP agents join the registry before anything looks an agent up
    registry.install_custom(config.custom_agents)
    status = LocalStatus(creds, config, launcher_pid=launcher_pid)
    status.clear_leftovers()
    client = CoreClient(creds.server, creds.token)
    session_map = SessionMap()
    _rebuild(session_map, tmux.list_panes)
    cswap = Cswap()
    external = ExternalTracker(client)
    # core attached a run of a handed-off session to its row: its handoff record goes
    attributor = Attributor(client, session_map, external, on_attached=handoff.remove)
    forwarder = Forwarder(client, paths.spool_dir(), paths.offsets_path(), attributor)
    channel = Channel(panel_ws_url(creds.server), creds.token)
    shell = shell_mod.MachineShell(channel, enabled=config.machine_shell)
    shell.kill_leftover()
    for kind in shell_mod.FRAMES:
        channel.handle(kind, shell.on_frame)
    probe_env = {**os.environ, "PATH": launchd_path_env()}
    paths.state_dir().mkdir(parents=True, exist_ok=True)
    catalog = agents_probe.Catalog(paths.agents_path(), {
        name: (lambda version, kind=kind: registry.catalog_entry(
                   kind, env=probe_env, cwd=paths.state_dir(), config=config, version=version),
               lambda kind=kind: kind.version(probe_env))
        for name, kind in registry.AGENTS.items()})
    codex = CodexAccounts(config.codex_homes, env=probe_env, cwd=paths.state_dir())
    # the chat follows a session the runtime runs from the items the runtime publishes, any
    # other from its history: Claude's transcript, or Codex's thread read by the session's
    # adapter or a one-shot app-server
    codex_threads = codex_history.Threads(config.codex_homes, env=probe_env,
                                          cwd=paths.state_dir())
    chat = ChatService(channel, session_map, external, live=lambda s: runtime.runs(s),
                       snapshot=lambda s: runtime.snapshot(s),
                       scan=lambda limit: history.scan(limit, others=codex_threads),
                       ask_history=lambda s, ack, after: runtime.history_for(s, ack, after),
                       read_history=functools.partial(registry.read_history, config=config,
                                                      env=probe_env, cwd=paths.state_dir()))
    runtime = Runtime(channel, session_map, paths.spool_dir(), catalog=catalog,
                      forbidden_modes=config.forbidden_modes, publish=chat.publish,
                      publish_replay=chat.publish_replay)
    # every session that outlived the last agent: its bridge replays what it kept
    for entry in session_map.entries():
        runtime.attach(entry)
    for kind in FRAMES:
        channel.handle(kind, runtime.on_frame)
    handlers = make_handlers(CommandContext(
        config, session_map, cswap, paths.spool_dir(), runtime, catalog,
        read_history=functools.partial(registry.read_history, config=config, env=probe_env,
                                       cwd=paths.state_dir())))
    for kind in CHAT_FRAMES:
        channel.handle(kind, chat.on_frame)
    queries = Queries(channel, config, commands=runtime.commands)
    for kind in QUERY_FRAMES:
        channel.handle(kind, queries.on_frame)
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
         ExtraThread("chat", CHAT_BOUND_SECONDS, chat.run),
         ExtraThread("runtime", RUNTIME_BOUND_SECONDS, runtime.run),
         ExtraThread("shell", SHELL_BOUND_SECONDS, shell.run),
         ExtraThread("agents", agents_probe.THREAD_BOUND_SECONDS,
                     agents_probe.run_catalog(catalog, time.time)),
         ExtraThread("codex-accounts", CODEX_ACCOUNTS_BOUND, codex.run)],
        attachments.sweep,
        status,
        KeepAwake(agent_pid=os.getpid()),
        LidGuard(),
        launcher_pid,
        sleep_state=power.sleep_state,
        prs=prs.PrReader().read,
        attach=runtime.attach,
        waiting=runtime.waiting,
        agents=catalog.current,
        codex_accounts=codex.current,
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
        print(f"mooring agent: no log file ({type(error).__name__})", file=sys.stderr)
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
    argparse.ArgumentParser(prog="mooring agent").parse_args(argv)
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
    log.info("mooring agent starting as machine %s", creds.machine_id)
    daemon.run(stop)
    log.info("mooring agent stopped")
    return 0
