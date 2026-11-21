"""history.py - past Claude conversations of a machine, and Continue. T3 builds it.

Prefixes: `hm hi hg`.
"""


def open(ctx) -> None:
    """`/history`: a fresh History screen."""
    ctx.tg.send_message(ctx.chat_id, "Not built yet")


def handle(ctx, callback: dict, route) -> None:
    ctx.tg.answer_callback(callback["id"], "Not built yet")
