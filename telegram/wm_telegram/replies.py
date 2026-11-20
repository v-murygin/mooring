"""replies.py - the owner's replies to session messages.

Stub: wired by task G2.
"""


def handle_reply(ctx, message) -> None:
    ctx.tg.send_message(ctx.chat_id, "Not available yet", reply_to=message["message_id"])
