"""The route table: every module's ROUTES, concatenated."""

from . import (
    answers,
    commands,
    events,
    handoff,
    health,
    joins,
    machines,
    outbox,
    presence,
    push,
    schedules,
    sessions,
    telegram_bot,
    telegram_chats,
    telegram_topics,
    tgsettings,
    watchdog,
)

ROUTES = (
    health.ROUTES
    + outbox.ROUTES
    + machines.ROUTES
    + joins.ROUTES
    + commands.ROUTES
    + sessions.ROUTES
    + handoff.ROUTES
    + events.ROUTES
    + answers.ROUTES
    + watchdog.ROUTES
    + tgsettings.ROUTES
    + telegram_bot.ROUTES
    + telegram_chats.ROUTES
    + telegram_topics.ROUTES
    + push.ROUTES
    + presence.ROUTES
    + schedules.ROUTES
)
