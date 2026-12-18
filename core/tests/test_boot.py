import json
import os
import signal
import subprocess
import sys
import time
import urllib.request
from pathlib import Path

from helpers import free_port

CORE_DIR = Path(__file__).resolve().parents[1]
TEST_DSN = os.environ.get("WM_TEST_DSN", "")


def test_core_boots_with_only_the_dsn_the_two_front_tokens_and_the_public_url():
    boot_port = free_port()
    env = {
        "PATH": os.environ["PATH"],
        "WM_DATABASE_URL": TEST_DSN,
        "WM_PANEL_TOKEN": "p",
        "WM_TELEGRAM_TOKEN": "t",
        "WM_PANEL_PUBLIC_URL": "https://panel.example.test",
        "WM_CORE_HOST": "127.0.0.1",
        "WM_CORE_PORT": str(boot_port),
    }
    proc = subprocess.Popen(
        [sys.executable, "-m", "wm_core.main"], cwd=CORE_DIR, env=env,
        stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
    )
    try:
        body = None
        deadline = time.monotonic() + 20
        while time.monotonic() < deadline:
            try:
                with urllib.request.urlopen(f"http://127.0.0.1:{boot_port}/api/health") as r:
                    assert r.status == 200
                    body = json.load(r)
                break
            except OSError:
                assert proc.poll() is None, "core exited during boot"
                time.sleep(0.3)
        assert body is not None, "core did not answer /api/health in 20 s"
        assert body["ok"] is True and body["db"] == "ok"
        assert set(body) == {"ok", "db", "outbox_undelivered", "outbox_oldest_age_seconds"}
        proc.send_signal(signal.SIGTERM)
        assert proc.wait(timeout=10) == 0
    finally:
        if proc.poll() is None:
            proc.kill()
            proc.wait()


def test_core_exits_naming_a_missing_env():
    proc = subprocess.run(
        [sys.executable, "-m", "wm_core.main"], cwd=CORE_DIR, env={"PATH": os.environ["PATH"]},
        capture_output=True, text=True, timeout=20,
        check=False,
    )
    assert proc.returncode == 1
    for key in ("WM_DATABASE_URL", "WM_PANEL_TOKEN", "WM_TELEGRAM_TOKEN", "WM_PANEL_PUBLIC_URL"):
        assert key in proc.stderr


def test_the_owner_zone_is_wm_tz_and_utc_when_unset():
    from zoneinfo import ZoneInfo

    from wm_core import scheduler

    assert scheduler.owner_tz({}) == ZoneInfo("UTC")
    assert scheduler.owner_tz({"WM_TZ": ""}) == ZoneInfo("UTC")
    assert scheduler.owner_tz({"WM_TZ": "Europe/Berlin"}) == ZoneInfo("Europe/Berlin")
