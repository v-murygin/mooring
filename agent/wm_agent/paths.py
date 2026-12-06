"""Where the agent keeps its files. Every function reads the environment and
`Path.home()` at call time, so a test that sets `WM_CONFIG_DIR`, `WM_STATE_DIR`
or `HOME` after import is honoured."""
import os
from pathlib import Path


def config_dir() -> Path:
    override = os.environ.get("WM_CONFIG_DIR")
    return Path(override) if override else Path.home() / ".config/workflow-murygin"


def state_dir() -> Path:
    override = os.environ.get("WM_STATE_DIR")
    return Path(override) if override else Path.home() / ".local/state/workflow-murygin"


def spool_dir() -> Path:
    return state_dir() / "spool"


def attachments_dir(session_id: int) -> Path:
    """Where a session's uploaded attachments go; not created here."""
    return state_dir() / "attachments" / f"cs-{session_id}"


def alive_path() -> Path:
    return state_dir() / "agent.alive"


def credentials_path() -> Path:
    return config_dir() / "credentials.json"


def config_path() -> Path:
    return config_dir() / "config.toml"


def offsets_path() -> Path:
    return state_dir() / "offsets.json"


def status_path() -> Path:
    return state_dir() / "status.json"


def watchdog_status_path() -> Path:
    return state_dir() / "watchdog.json"


def owner_marker_path() -> Path:
    return state_dir() / "watchdog.owner"


def tools_latest_path() -> Path:
    return state_dir() / "tools-latest.json"


def control_lock_path() -> Path:
    return state_dir() / "control.lock"


def agents_path() -> Path:
    """The model catalog each agent reported last (`agents_probe.Catalog`)."""
    return state_dir() / "agents.json"


def accounts_reread_path() -> Path:
    return state_dir() / "accounts.reread"
