"""answer_buttons.py - answer buttons on a waiting session's message.

Stub: wired by task G3.
"""


def handle_answer_callback(ctx, callback) -> None:
    ctx.tg.answer_callback(callback["id"], "Not available yet")


def handle_other_reply(ctx, message, target: dict) -> None:
    ctx.tg.send_message(ctx.chat_id, "Not available yet", reply_to=message["message_id"])
