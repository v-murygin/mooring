"""machines_view.py - the Machines list and the Machine card. T4 builds them.

Prefixes: `ml m wd wdc wu`.
"""


def open(ctx) -> None:
    """`/machines`: a fresh Machines list."""
    ctx.tg.send_message(ctx.chat_id, "Not built yet")


def open_card(ctx, mid: int) -> None:
    """`/start m<id>`: a fresh card of that machine."""
    ctx.tg.send_message(ctx.chat_id, "Not built yet")


def handle(ctx, callback: dict, route) -> None:
    ctx.tg.answer_callback(callback["id"], "Not built yet")
