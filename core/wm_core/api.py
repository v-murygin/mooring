"""The route table: every module's ROUTES, concatenated."""

from . import (
    answers,
    commands,
    events,
    health,
    machines,
    outbox,
    push,
    schedules,
    sessions,
    tgsettings,
    watchdog,
)

ROUTES = (
    health.ROUTES
    + outbox.ROUTES
    + machines.ROUTES
    + commands.ROUTES
    + sessions.ROUTES
    + events.ROUTES
    + answers.ROUTES
    + watchdog.ROUTES
    + tgsettings.ROUTES
    + push.ROUTES
    + schedules.ROUTES
)
