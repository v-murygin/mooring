"""Deliveries: one row per chat a notice goes to, made with the notice.

A notice goes to every linked chat that is not muted, or to the one chat it names. A chat linked
later gets no older notice; a chat muted, unlinked or left behind by another bot has its open
deliveries dropped in the same transaction.
"""

# A chat whose last this many answers from Telegram were all refusals shows as refusing.
REFUSING_AFTER = 5


def targets(conn) -> list[int]:
    """The linked chats that are not muted. Read FOR SHARE: a notice queued while a chat is being
    muted or unlinked waits for that change and then leaves the chat out."""
    rows = conn.execute(
        "SELECT chat_id FROM telegram_chats WHERE NOT muted ORDER BY chat_id FOR SHARE"
    ).fetchall()
    return [r["chat_id"] for r in rows]


def make(conn, notification_id: int, chat_id: int | None) -> int:
    """The deliveries of a new notice: to every target, or to `chat_id` alone while it is linked
    (muted or not). The number made."""
    if chat_id is None:
        chats = targets(conn)
    else:
        chats = [r["chat_id"] for r in conn.execute(
            "SELECT chat_id FROM telegram_chats WHERE chat_id = %s FOR SHARE", (chat_id,)
        ).fetchall()]
    if chats:
        conn.execute(
            "INSERT INTO notification_deliveries (notification_id, chat_id) "
            "SELECT %s, unnest(%s::bigint[])",
            (notification_id, chats),
        )
    return len(chats)


def drop_open(conn, chat_id: int | None) -> int:
    """Mark the chat's undelivered deliveries delivered and suppressed (None: every chat's); the
    number dropped. Locks in id order, the order every claim takes."""
    return conn.execute(
        "UPDATE notification_deliveries SET delivered_at = now(), suppressed_at = now() "
        "WHERE (notification_id, chat_id) IN (SELECT notification_id, chat_id "
        "FROM notification_deliveries WHERE delivered_at IS NULL AND refused_at IS NULL "
        "AND (%(chat)s::bigint IS NULL OR chat_id = %(chat)s) "
        "ORDER BY notification_id, chat_id FOR UPDATE)",
        {"chat": chat_id},
    ).rowcount


def backfill(conn, chat_id: int) -> int:
    """The env chat imported into a database that sent to it before chats existed: the notices
    still undelivered get a delivery to it, the ones already sent record their message id (so a
    reply to them still finds its session), and the prompts get its chat and their key. The number of
    undelivered notices it now gets."""
    conn.execute(
        "INSERT INTO notification_deliveries (notification_id, chat_id, telegram_message_id, "
        "delivered_at) SELECT id, %s, telegram_message_id, delivered_at FROM notifications "
        "WHERE delivered_at IS NOT NULL AND telegram_message_id IS NOT NULL "
        "ON CONFLICT DO NOTHING",
        (chat_id,),
    )
    made = conn.execute(
        "INSERT INTO notification_deliveries (notification_id, chat_id) "
        "SELECT n.id, %(chat)s FROM notifications n "
        "WHERE n.delivered_at IS NULL AND n.refused_at IS NULL "
        "AND (n.chat_id IS NULL OR n.chat_id = %(chat)s) "
        "AND NOT EXISTS (SELECT 1 FROM notification_deliveries d WHERE d.notification_id = n.id) "
        "ON CONFLICT DO NOTHING",
        {"chat": chat_id},
    ).rowcount
    settle_prompts(conn, chat_id)
    return made


def settle_prompts(conn, chat_id: int | None) -> None:
    """Give every prompt without a chat to `chat_id` (None: delete them, no chat can claim them
    any more), then key the prompts on the chat and the message, as the schema does at a
    start."""
    if chat_id is None:
        conn.execute("DELETE FROM telegram_prompts WHERE chat_id IS NULL")
    else:
        conn.execute("UPDATE telegram_prompts SET chat_id = %s WHERE chat_id IS NULL", (chat_id,))
    key = conn.execute(
        "SELECT pg_get_constraintdef(oid) AS d FROM pg_constraint "
        "WHERE conname = 'telegram_prompts_pkey'"
    ).fetchone()
    if key is not None and key["d"] == "PRIMARY KEY (telegram_message_id)":
        conn.execute("ALTER TABLE telegram_prompts DROP CONSTRAINT telegram_prompts_pkey")
        conn.execute("ALTER TABLE telegram_prompts ADD PRIMARY KEY (chat_id, telegram_message_id)")


def refusing(conn, chat_id: int) -> bool:
    """Whether Telegram refused the chat's last REFUSING_AFTER deliveries. A dropped or
    suppressed delivery is no answer from Telegram and does not count either way. A chat's
    deliveries are claimed oldest first, so the newest notices are its latest answers."""
    rows = conn.execute(
        "SELECT refused_at IS NOT NULL AS refused FROM notification_deliveries "
        "WHERE chat_id = %s AND (refused_at IS NOT NULL "
        "OR (delivered_at IS NOT NULL AND suppressed_at IS NULL)) "
        "ORDER BY notification_id DESC LIMIT %s",
        (chat_id, REFUSING_AFTER),
    ).fetchall()
    return len(rows) == REFUSING_AFTER and all(r["refused"] for r in rows)
