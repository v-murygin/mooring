"""actions.py - the core calls a screen press or a prompt reply acts with.

Each returns `(ok, text)`: `text` is what the owner reads (a toast or a reply line), plain
and at most 200 characters - escape it before it goes into an HTML message. A refusal
carries core's own detail; an unreachable core says nothing was done. The double-tap guard
is the caller's (`ui.once`): these post every time they are called.
"""

from .core import CoreDown, CoreRefused
from .ui import TOAST_CHARS, short


def _post(ctx, path: str, body: dict, sent: str, not_done: str) -> tuple[bool, str]:
    try:
        ctx.core.call("POST", path, body)
    except CoreRefused as err:
        return False, short(err.detail, TOAST_CHARS)
    except CoreDown:
        return False, f"Core is unreachable - {not_done}"
    return True, sent


def stop(ctx, s: int) -> tuple[bool, str]:
    return _post(ctx, f"/api/sessions/{s}/stop", {}, "Stop sent", "not stopped")


def resume(ctx, s: int, message: str | None = None) -> tuple[bool, str]:
    body = {} if message is None else {"message": message}
    return _post(ctx, f"/api/sessions/{s}/resume", body, "Resume sent", "not resumed")


def watchdog(ctx, mid: int, command: str, tag: str | None = None) -> tuple[bool, str]:
    """`command` is the watchdog's word (`restart`, `start`, `stop`, `update` with `tag`)."""
    body = {"command": command} if tag is None else {"command": command, "tag": tag}
    return _post(ctx, f"/api/machines/{mid}/watchdog/commands", body, "Sent to the watchdog",
                 "not sent")
