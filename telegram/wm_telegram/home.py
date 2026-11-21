"""home.py - the Home screen: counts and shortcuts (`/home`, `/start`, `h`). T1 builds it."""


def open(ctx) -> None:
    """`/home` and `/start`: a fresh Home screen."""
    ctx.tg.send_message(ctx.chat_id, "Not built yet")


def handle(ctx, callback: dict, route) -> None:
    """`h`: render or refresh Home."""
    ctx.tg.answer_callback(callback["id"], "Not built yet")
