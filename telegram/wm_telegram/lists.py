"""lists.py - the /sessions and /machines commands.

Stub: wired by task G2.
"""


def handle_command(ctx, message, name: str) -> None:
    ctx.tg.send_message(ctx.chat_id, "Not available yet", reply_to=message["message_id"])
