"""sessions_view.py - the Sessions list and the Session card. T1 builds them.

Prefixes: `sl s sc sx sxc rn rp tp`.
"""


def open(ctx, f: str) -> None:
    """`/inbox` (`f` = "n") and `/sessions` (`f` = "a"): a fresh Sessions list."""
    ctx.tg.send_message(ctx.chat_id, "Not built yet")


def open_card(ctx, s: int) -> None:
    """`/start s<id>`: a fresh card of that session."""
    ctx.tg.send_message(ctx.chat_id, "Not built yet")


def handle(ctx, callback: dict, route) -> None:
    ctx.tg.answer_callback(callback["id"], "Not built yet")
