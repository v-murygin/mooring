"""Telegram topics of sessions: make, bind and recreate one.

Core holds the binding `(chat_id, session_id) -> topic id` and keeps the first one bound; this
module makes the topic in Telegram and binds it. Errors from Telegram and core propagate
unchanged (HTTPError, transport errors, CoreDown, CoreRefused); the caller decides.

Log lines carry exception type names only.
"""

import logging

from .core import CoreDown, CoreRefused

log = logging.getLogger("wm-telegram")


def _discard(tg, chat_id, made) -> None:
    """Delete a topic this call made and will not use; best effort."""
    try:
        tg.delete_forum_topic(chat_id, made)
    except Exception as err:  # noqa: BLE001 - best effort
        log.warning("unused topic delete failed: %s", type(err).__name__)


def _bind_new(core, tg, chat_id, session_id, made, gone_id=None) -> int:
    try:
        if gone_id is not None:
            core.drop_topic(chat_id, session_id, gone_id)
        stored = core.bind_topic(chat_id, session_id, made)["message_thread_id"]
    except (CoreDown, CoreRefused):
        _discard(tg, chat_id, made)  # an unbound topic would never be swept: no orphan per notice
        raise
    if stored != made:  # another creator bound first: ours is an empty duplicate
        _discard(tg, chat_id, made)
    return stored


def ensure(core, tg, chat_id, session_id, known=None) -> int:
    """The topic id to send the session's messages into, making and binding one when none is
    bound. `known` is core's answer when the caller has it (`{message_thread_id, name}`)."""
    known = known if known is not None else core.topic(chat_id, session_id)
    if known.get("message_thread_id") is not None:
        return known["message_thread_id"]
    return _bind_new(core, tg, chat_id, session_id, tg.create_forum_topic(chat_id, known["name"]))


def recreate(core, tg, chat_id, session_id, gone_id, name) -> int:
    """A new topic for a session whose topic `gone_id` is gone: made, then the dead binding
    dropped, then the new one bound."""
    # create FIRST: when Telegram refuses (topic mode just switched off) the old binding stays
    return _bind_new(core, tg, chat_id, session_id, tg.create_forum_topic(chat_id, name), gone_id)


def url(username, topic_id) -> str | None:
    """The link that opens a topic of the bot's chat; None without a bot username."""
    return f"https://t.me/{username}/{topic_id}" if username else None
