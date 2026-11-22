"""Env-validation tests for the telegram entrypoint (subprocess: exit 1)."""

import os
import pathlib
import subprocess
import sys
import urllib.error

TG_DIR = pathlib.Path(__file__).resolve().parents[1]

ENV = {
    "WM_TELEGRAM_BOT_TOKEN": "x",
    "WM_TELEGRAM_CHAT_ID": "1",
    "WM_CORE_URL": "http://wm-core:8000",
    "WM_TELEGRAM_TOKEN": "x",
    "WM_PANEL_INTERNAL_URL": "http://wm-panel:8001",
    "WM_PANEL_PUBLIC_URL": "https://panel.example",
}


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
    proc = _run({"PATH": os.environ.get("PATH", ""), **ENV,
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
    from wm_telegram import main as tg_main

    assert tg_main.bot_id_of("7000001:AAH-secret_part") == 7000001
    assert tg_main.bot_id_of("12345") == 12345
    for token in ("", "x", ":abc", "abc:def", "-5:abc", "١٢:abc"):
        assert tg_main.bot_id_of(token) == 0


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

    tg = FakeTelegram()
    attempts = []

    def set_my_commands(commands, chat_id):
        attempts.append(1)
        if len(attempts) <= fail_times:
            raise urllib.error.URLError("down")

    tg.set_my_commands = set_my_commands
    return tg, attempts


def test_failing_first_attempt_then_success_registers_once():
    sys.path.insert(0, str(TG_DIR))
    from wm_telegram import main as tg_main

    tg, attempts = _flaky(1)
    stop, log = _Stop(), []
    tg_main.register_commands_until_ok(tg, 42, stop, log=log.append)
    assert len(attempts) == 2
    assert stop.waits == [5]
    assert log == ["telegram setMyCommands failed: URLError"]


def test_repeated_failures_back_off_then_every_five_minutes():
    sys.path.insert(0, str(TG_DIR))
    from wm_telegram import main as tg_main

    tg, attempts = _flaky(100)
    stop = _Stop(stop_after=4)
    tg_main.register_commands_until_ok(tg, 42, stop, log=[].append)
    assert stop.waits == [5, 30, 300, 300]
    assert len(attempts) == 4


def test_success_stops_the_retries():
    sys.path.insert(0, str(TG_DIR))
    from wm_telegram import main as tg_main

    tg, attempts = _flaky(0)
    stop = _Stop()
    tg_main.register_commands_until_ok(tg, 42, stop, log=[].append)
    assert len(attempts) == 1
    assert stop.waits == []
