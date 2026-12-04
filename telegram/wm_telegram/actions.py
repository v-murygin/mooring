"""actions.py - the core calls a screen press or a prompt reply acts with.

Each returns `(ok, text)`: `text` is what the owner reads (a toast or a reply line), plain
and at most 200 characters - escape it before it goes into an HTML message. A refusal
carries core's own detail; an unreachable core says nothing was done. The double-tap guard
is the caller's (`ui.once`): these post every time they are called.
"""

from .core import CoreDown, CoreRefused
from .ui import CORE_DOWN, TOAST_CHARS, short


def _post(ctx, path: str, body: dict, sent: str, not_done: str) -> tuple[bool, str]:
    try:
        ctx.core.call("POST", path, body)
    except CoreRefused as err:
        return False, short(err.detail, TOAST_CHARS)
    except CoreDown:
        return False, f"{CORE_DOWN} - {not_done}"
    return True, sent


def stop(ctx, s: int) -> tuple[bool, str]:
    return _post(ctx, f"/api/sessions/{s}/stop", {}, "Stop sent", "not stopped")


def archive(ctx, s: int, undo: bool = False) -> tuple[bool, str]:
    """Hide an ended session from the lists, or bring it back (`undo`)."""
    if undo:
        return _post(ctx, f"/api/sessions/{s}/unarchive", {}, "Unarchived", "not unarchived")
    return _post(ctx, f"/api/sessions/{s}/archive", {}, "Archived", "not archived")


def resume(ctx, s: int, message: str | None = None,
           model: str | None = None) -> tuple[bool, str]:
    """`model` for a session with none of its own (external, `wm run`): core refuses such a
    resume without a model, effort and permission mode; effort and mode are the short form's."""
    body = {} if message is None else {"message": message}
    if model is not None:
        body.update(model=model, effort="high", permission_mode="auto")
    return _post(ctx, f"/api/sessions/{s}/resume", body, "Resume sent", "not resumed")


def typed(ctx, s: int) -> None:
    """Tell core that keys reached the session from Telegram (`remote.py` notices the first
    input after a quiet stretch). Best effort: a failure here never changes what the owner
    reads about the keys themselves."""
    try:
        ctx.core.call("POST", f"/api/sessions/{s}/typed", {})
    except (CoreDown, CoreRefused):
        pass


def watchdog(ctx, mid: int, command: str, machine_name: str,
             tag: str | None = None) -> tuple[bool, str]:
    """`command` is the watchdog's word (`restart`, `start`, `stop`, `update` with `tag`)."""
    body = {"command": command} if tag is None else {"command": command, "tag": tag}
    sent = short(f"Sent - {machine_name}'s watchdog picks it up shortly", TOAST_CHARS)
    return _post(ctx, f"/api/machines/{mid}/watchdog/commands", body, sent, "not sent")
