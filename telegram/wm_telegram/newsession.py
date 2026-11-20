"""newsession.py - the new-session short form: a draft message and its buttons.

Stub: wired by task G4.
"""


def handle_draft(ctx, message) -> None:
    ctx.tg.send_message(ctx.chat_id, "Not available yet", reply_to=message["message_id"])


def handle_ns_callback(ctx, callback) -> None:
    ctx.tg.answer_callback(callback["id"], "Not available yet")
