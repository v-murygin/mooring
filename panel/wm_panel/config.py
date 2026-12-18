"""Environment for the panel, resolved once and refused if incomplete."""
import os

CORE_URL = os.environ.get("WM_CORE_URL", "").rstrip("/")
PANEL_TOKEN = os.environ.get("WM_PANEL_TOKEN", "")
TELEGRAM_TOKEN = os.environ.get("WM_TELEGRAM_TOKEN", "")
ACCESS_TEAM_DOMAIN = os.environ.get("WM_ACCESS_TEAM_DOMAIN", "")
ACCESS_AUD = os.environ.get("WM_ACCESS_AUD", "")
AGENT_INSTALL = os.environ.get("WM_AGENT_INSTALL", "")
PUBLIC_URL = os.environ.get("WM_PANEL_PUBLIC_URL", "").rstrip("/")
PANEL_PORT = int(os.environ.get("WM_PANEL_PORT", "8080"))
INTERNAL_PORT = int(os.environ.get("WM_PANEL_INTERNAL_PORT", "8001"))
# Web push (optional): base64url uncompressed P-256 point, base64url raw 32-octet scalar, and
# the VAPID `sub` (a URL, never a personal address; the panel's own by default). Without both
# keys push is off.
VAPID_PUBLIC_KEY = os.environ.get("WM_VAPID_PUBLIC_KEY", "")
VAPID_PRIVATE_KEY = os.environ.get("WM_VAPID_PRIVATE_KEY", "")
VAPID_SUBJECT = os.environ.get("WM_VAPID_SUBJECT", "") or PUBLIC_URL

_missing = [
    name
    for name, value in (
        ("WM_CORE_URL", CORE_URL),
        ("WM_PANEL_TOKEN", PANEL_TOKEN),
        ("WM_TELEGRAM_TOKEN", TELEGRAM_TOKEN),
        ("WM_PANEL_PUBLIC_URL", PUBLIC_URL),
    )
    if not value
]
if _missing:
    raise RuntimeError(f"unset: {', '.join(_missing)}")
