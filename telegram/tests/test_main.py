"""Env-validation tests for the telegram entrypoint (subprocess: exit 1)."""

import os
import pathlib
import subprocess
import sys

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
