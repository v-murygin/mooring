"""Replaced by task C3."""

from datetime import datetime

ROUTES = []


def reconcile(
    conn, machine_id: int, snapshot: list[dict] | None, boot_time: datetime | None, now: datetime
) -> None:
    return None


def on_command_result(conn, command: dict, now: datetime) -> None:
    return None


def on_command_expired(conn, command: dict, now: datetime) -> None:
    return None


def on_command_timeout(conn, command: dict, now: datetime) -> None:
    return None
