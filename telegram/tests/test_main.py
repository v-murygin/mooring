"""The telegram entrypoint: its env, the watchdog, the command menu and what it logs."""

import io
import logging
import os
import pathlib
import signal
import subprocess
import sys
import threading
import urllib.error

import pytest

TG_DIR = pathlib.Path(__file__).resolve().parents[1]

ENV = {
    "WM_CORE_URL": "http://wm-core:8000",
    "WM_TELEGRAM_TOKEN": "x",
    "WM_PANEL_INTERNAL_URL": "http://wm-panel:8001",
    "WM_PANEL_PUBLIC_URL": "https://panel.example",
}
TOKEN = "7000001:" + "S" * 35
PAIR = {"WM_TELEGRAM_BOT_TOKEN": TOKEN, "WM_TELEGRAM_CHAT_ID": "1"}


def _run(env):
    return subprocess.run(
        [sys.executable, "-m", "wm_telegram.main"],
        cwd=str(TG_DIR),
        env=env,
        capture_output=True,
        text=True,
        check=False,
    )


def test_missing_env_exits_1_naming_keys():
    proc = _run({"PATH": os.environ.get("PATH", "")})
    assert proc.returncode == 1
    assert "missing required env" in proc.stderr
    for key in ENV:
        assert key in proc.stderr


def test_required_env_is_the_documented_set():
    sys.path.insert(0, str(TG_DIR))
    from wm_telegram import main as tg_main

    assert tg_main.REQUIRED_ENV == tuple(ENV)


def test_missing_env_helper_lists_only_absent():
    sys.path.insert(0, str(TG_DIR))
    from wm_telegram import main as tg_main

    present = {k: v for k, v in ENV.items() if k != "WM_PANEL_PUBLIC_URL"}
    assert tg_main.missing_env(present) == ["WM_PANEL_PUBLIC_URL"]
    assert tg_main.missing_env(ENV) == []


def test_bad_chat_id_exits_1():
    proc = _run({"PATH": os.environ.get("PATH", ""), **ENV, **PAIR,
                 "WM_TELEGRAM_CHAT_ID": "not-a-number"})
    assert proc.returncode == 1
    assert "WM_TELEGRAM_CHAT_ID must be an integer" in proc.stderr


def test_workers_fresh_reads_every_workers_last_turn():
    sys.path.insert(0, str(TG_DIR))
    from wm_telegram import main as tg_main

    stale = tg_main.STALE_SECONDS
    beats = {"telegram": 1000.0, "delivery": 1000.0 - stale}
    assert tg_main.workers_fresh(beats, ["telegram", "delivery"], 1000.0)
    assert not tg_main.workers_fresh(beats, ["telegram", "delivery"], 1000.5)
    assert not tg_main.workers_fresh({"telegram": 1000.0}, ["telegram", "delivery"], 1000.0)


def test_the_healthcheck_reads_the_heartbeat_not_core():
    sys.path.insert(0, str(TG_DIR))
    from wm_telegram import main as tg_main

    line = next(row for row in (TG_DIR / "Dockerfile").read_text().splitlines()
                if row.startswith("HEALTHCHECK"))
    assert tg_main.HEARTBEAT_PATH in line
    assert "WM_CORE_URL" not in line


def test_bot_id_is_the_token_prefix():
    sys.path.insert(0, str(TG_DIR))
    from wm_telegram import holder

    assert holder.bot_id_of("7000001:AAH-secret_part") == 7000001
    assert holder.bot_id_of("12345") == 12345
    for token in ("", "x", ":abc", "abc:def", "-5:abc", "١٢:abc"):
        assert holder.bot_id_of(token) == 0


def test_commands_are_the_menu_list():
    sys.path.insert(0, str(TG_DIR))
    from conftest import FakeTelegram

    from wm_telegram import bot
    from wm_telegram import main as tg_main

    expected = [
        ("home", "Counts and shortcuts"),
        ("inbox", "Sessions that need input"),
        ("sessions", "Active sessions"),
        ("new", "Start a session"),
        ("history", "Continue a past conversation"),
        ("machines", "Machines, accounts, agent"),
        ("schedules", "Recurring sessions"),
        ("settings", "Quiet hours and notifications"),
        ("help", "What this bot does"),
    ]
    assert list(bot.COMMANDS) == expected
    # every menu command is one the bot opens, and the help text names it
    for name, _ in expected:
        assert f"/{name}" in bot.HELP or name == "help"

    tg = FakeTelegram()
    tg_main.register_commands(tg, 42, log=[].append)
    assert tg.calls == [("set_my_commands", {"commands": bot.COMMANDS, "chat_id": 42})]

    def refused(commands, chat_id):
        raise urllib.error.HTTPError("https://api.telegram.org/botSECRET/setMyCommands", 400,
                                     "Bad Request", None, None)

    tg.set_my_commands = refused
    log = []
    tg_main.register_commands(tg, 42, log=log.append)
    assert log == ["telegram setMyCommands failed: HTTPError"]


class _Stop:
    """A stop flag whose wait() records the delay and never sleeps."""

    def __init__(self, stop_after=None):
        self.waits = []
        self.stop_after = stop_after

    def is_set(self):
        return self.stop_after is not None and len(self.waits) >= self.stop_after

    def wait(self, seconds):
        self.waits.append(seconds)
        return self.is_set()


def _flaky(fail_times):
    from conftest import FakeTelegram

    from wm_telegram.holder import BotHolder

    tg = FakeTelegram()
    attempts = []

    def set_my_commands(commands, chat_id):
        attempts.append(1)
        if len(attempts) <= fail_times:
            raise urllib.error.URLError("down")

    tg.set_my_commands = set_my_commands
    held = BotHolder(make_client=lambda _token: tg)
    held.swap(TOKEN, 7000001, 1)
    return held, attempts


def _linked(*chat_ids):
    from wm_telegram.link import LinkedChats

    linked = LinkedChats(None)
    linked.update([{"chat_id": chat_id, "muted": False} for chat_id in chat_ids])
    return linked


def test_failing_first_attempt_then_success_registers_once():
    sys.path.insert(0, str(TG_DIR))
    from wm_telegram import main as tg_main

    tg, attempts = _flaky(1)
    stop, log = _Stop(), []
    tg_main.register_commands_until_ok(tg, _linked(42), 42, stop, log=log.append)
    assert len(attempts) == 2
    assert stop.waits == [5]
    assert log == ["telegram setMyCommands failed: URLError"]


def test_repeated_failures_back_off_then_every_five_minutes():
    sys.path.insert(0, str(TG_DIR))
    from wm_telegram import main as tg_main

    tg, attempts = _flaky(100)
    stop = _Stop(stop_after=4)
    tg_main.register_commands_until_ok(tg, _linked(42), 42, stop, log=[].append)
    assert stop.waits == [5, 30, 300, 300]
    assert len(attempts) == 4


def test_success_stops_the_retries():
    sys.path.insert(0, str(TG_DIR))
    from wm_telegram import main as tg_main

    tg, attempts = _flaky(0)
    stop = _Stop()
    tg_main.register_commands_until_ok(tg, _linked(42), 42, stop, log=[].append)
    assert len(attempts) == 1
    assert stop.waits == []


def test_a_menu_waits_for_a_bot():
    sys.path.insert(0, str(TG_DIR))
    from wm_telegram import main as tg_main
    from wm_telegram.holder import BotHolder

    stop = _Stop(stop_after=2)
    log = []
    tg_main.register_commands_until_ok(BotHolder(), _linked(42), 42, stop, log=log.append)
    assert stop.waits == [5, 30] and log == []


def test_a_menu_stops_retrying_once_its_chat_is_unlinked():
    sys.path.insert(0, str(TG_DIR))
    from wm_telegram import main as tg_main

    tg, attempts = _flaky(100)
    linked = _linked(42)

    class Unlinking(_Stop):
        def wait(self, seconds):
            if len(self.waits) == 1:  # the owner unlinks the chat in the panel
                linked.update([])
            return super().wait(seconds)

    stop = Unlinking()
    tg_main.register_commands_until_ok(tg, linked, 42, stop, log=[].append)
    assert stop.waits == [5, 30] and len(attempts) == 2


def test_env_pair_optional(monkeypatch, tmp_path, caplog):
    sys.path.insert(0, str(TG_DIR))
    from fake_core import BotConfig, FakeCore

    from wm_telegram import bot
    from wm_telegram import main as tg_main

    assert tg_main.missing_env(ENV) == []
    assert tg_main.env_pair(ENV) is None
    assert tg_main.env_pair({**ENV, **PAIR}) == (TOKEN, 1)
    assert tg_main.env_pair({**ENV, "WM_TELEGRAM_BOT_TOKEN": TOKEN}) is None
    assert tg_main.env_pair({**ENV, "WM_TELEGRAM_CHAT_ID": "1"}) is None
    with pytest.raises(ValueError):
        tg_main.env_pair({**ENV, **PAIR, "WM_TELEGRAM_CHAT_ID": "x"})
    pasted = {"WM_TELEGRAM_BOT_TOKEN": f" {TOKEN}\n", "WM_TELEGRAM_CHAT_ID": " 1\n"}
    assert tg_main.env_pair({**ENV, **pasted}) == (TOKEN, 1)
    lines = []
    for half in ({"WM_TELEGRAM_BOT_TOKEN": TOKEN}, {"WM_TELEGRAM_CHAT_ID": "1"},
                 {"WM_TELEGRAM_BOT_TOKEN": TOKEN, "WM_TELEGRAM_CHAT_ID": "  "}):
        assert tg_main.env_pair({**ENV, **half}, log=lines.append) is None
    assert lines == [("only one of WM_TELEGRAM_BOT_TOKEN and WM_TELEGRAM_CHAT_ID is set: "
                      "both are ignored")] * 3
    assert tg_main.env_pair(ENV, log=lines.append) is None and len(lines) == 3

    # started with no pair and no bot in core: it runs, idles and stops on SIGTERM
    caplog.set_level(logging.INFO, logger="wm-telegram")
    core = FakeCore().start()
    core.router = BotConfig().route
    try:
        for key in PAIR:
            monkeypatch.delenv(key, raising=False)
        for key, value in {**ENV, "WM_CORE_URL": core.url}.items():
            monkeypatch.setenv(key, value)
        monkeypatch.setattr(tg_main, "HEARTBEAT_PATH", str(tmp_path / "alive"))
        monkeypatch.setattr(bot, "IDLE_SECONDS", 0.01)
        handlers = {}
        monkeypatch.setattr(tg_main.signal, "signal", lambda sig, fn: handlers.update({sig: fn}))
        idle = threading.Event()

        class Seen(logging.Handler):
            def emit(self, record):
                if record.getMessage() == "no bot configured":
                    idle.set()

        seen = Seen()
        tg_main.log.addHandler(seen)

        def stop_when_idle():
            idle.wait(10)
            handlers[signal.SIGTERM](signal.SIGTERM, None)

        threading.Thread(target=stop_when_idle, daemon=True).start()
        try:
            assert tg_main.main() == 0
        finally:
            tg_main.log.removeHandler(seen)
        assert idle.is_set()
        assert ("GET", "/api/telegram/config", None) in core.calls
        assert not any(path == "/api/telegram/import" for _, path, _ in core.calls)
    finally:
        core.stop()


def test_log_lines_carry_exception_types_only(fake_core, tg):
    from fake_core import BotConfig

    from wm_telegram import bot, delivery
    from wm_telegram import main as tg_main
    from wm_telegram.bot import BotContext
    from wm_telegram.core import Core
    from wm_telegram.holder import BotHolder, Follower
    from wm_telegram.link import LinkedChats

    secret = TOKEN.split(":", 1)[1]

    def refusal(method, code=401):
        return urllib.error.HTTPError(f"https://api.telegram.org/bot{TOKEN}/{method}", code,
                                      f"bot{TOKEN}", None, io.BytesIO(TOKEN.encode()))

    def down(method):
        return urllib.error.URLError(f"https://api.telegram.org/bot{TOKEN}/{method}")

    class Refusing:
        token = TOKEN

        def get_me(self):
            raise refusal("getMe")

        def get_updates(self, offset, timeout=50):
            raise down("getUpdates")

        def send_message(self, *args, **kwargs):
            raise refusal("sendMessage", 400)

        def set_my_commands(self, commands, chat_id):
            raise down("setMyCommands")

    lines = []
    config = BotConfig(token=TOKEN, chats=[42])
    fake_core.router = config.route
    core = Core(fake_core.url, "t", timeout=2)
    held = BotHolder(make_client=lambda _token: Refusing())
    linked = LinkedChats(core)
    Follower(core, held, linked, make_client=lambda _token: Refusing(), log=lines.append).turn()
    held.swap(TOKEN, 7000001, 1)

    ctx = BotContext(core=core, tg=None, chat_id=0, panel=None, panel_url="https://p")
    turns = iter([False, True])
    bot.poll_loop(ctx, held, linked, lambda: next(turns), log=lines.append,
                  sleep=lambda _s: None)

    claims = iter([{"id": 7, "chat_id": 42, "title": "T", "text": "x"}])

    def claim_router(method, path, body):
        if path == "/api/outbox/claim":
            return 200, {"notification": next(claims, None)}
        return config.route(method, path, body)

    fake_core.router = claim_router
    sleeps = []
    delivery.delivery_loop(core, held, lambda: len(sleeps) >= 1, sleep_fn=sleeps.append,
                           log=lines.append)
    tg_main.register_commands(Refusing(), 42, log=lines.append)

    assert lines == [
        "telegram token refused (version 1): HTTPError",
        "telegram poll error: URLError",
        "outbox send refused for #7 (1/5): HTTPError",
        "telegram setMyCommands failed: URLError",
    ]
    assert not any(secret in line or "/bot" in line for line in lines)
    assert not any(secret in str(body) for _, _, body in fake_core.calls
                   if body is not None and "token" not in body)
