"""live.py - the Stop button of a live status message (core's `live.py` writes the message).

`lx:<s>` turns the message's keyboard into a confirm in place; `lxc:<s>` stops the session once
per ask; `lxn:<s>` cancels. Both give the message its Stop button back; the next edit from core
writes the keyboard again anyway.
"""

from . import actions, nav, ui
from .delivery import build_keyboard


def _message_id(callback: dict) -> int:
    return callback["message"]["message_id"]


def _stop_markup(ctx, s: int) -> dict:
    """The keyboard core writes on a live message: Stop, then Show session and the panel."""
    panel = {"text": "Open in panel", "url": f"{ctx.panel_url.rstrip('/')}/sessions/{s}"}
    stop = {"text": "Stop", "data": nav.live_stop(s), "style": "danger"}
    return build_keyboard([panel], [stop], s)


def confirm_markup(s: int) -> dict:
    return ui.keyboard([[
        ui.button(f"Stop cs-{s}", nav.live_stop(s, confirm=True), style="danger"),
        ui.button("Cancel", nav.live_cancel(s))]])


def _ask(ctx, callback: dict, s: int) -> None:
    ui.release("lxc", ctx.chat_id, _message_id(callback))
    ctx.tg.edit_reply_markup(ctx.chat_id, _message_id(callback), confirm_markup(s))
    ctx.tg.answer_callback(callback["id"])


def _stop(ctx, callback: dict, s: int) -> None:
    message_id = _message_id(callback)
    if not ui.once("lxc", ctx.chat_id, message_id):
        ctx.tg.answer_callback(callback["id"], "Already sent")
        return
    ok, text = actions.stop(ctx, s)
    if not ok and text.startswith(ui.CORE_DOWN):
        ui.release("lxc", ctx.chat_id, message_id)
        ctx.tg.answer_callback(callback["id"], text)  # keep the confirm: nothing was sent
        return
    if not ok:
        ui.release("lxc", ctx.chat_id, message_id)
    ctx.tg.edit_reply_markup(ctx.chat_id, message_id, _stop_markup(ctx, s))
    ctx.tg.answer_callback(callback["id"], text)


def handle(ctx, callback: dict, route) -> None:
    s = route.args["s"]
    if route.prefix == "lx":
        _ask(ctx, callback, s)
    elif route.prefix == "lxc":
        _stop(ctx, callback, s)
    else:
        ctx.tg.edit_reply_markup(ctx.chat_id, _message_id(callback), _stop_markup(ctx, s))
        ctx.tg.answer_callback(callback["id"])
