"""settings_view.py - quiet hours and notification kinds (`/settings`, `cf`). T5 builds it."""


def open(ctx) -> None:
    """`/settings`: a fresh Settings screen."""
    ctx.tg.send_message(ctx.chat_id, "Not built yet")


def handle(ctx, callback: dict, route) -> None:
    ctx.tg.answer_callback(callback["id"], "Not built yet")
