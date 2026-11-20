"""The route table: every module's ROUTES, concatenated."""

from . import answers, commands, events, health, machines, outbox, sessions, watchdog

ROUTES = (
    health.ROUTES
    + outbox.ROUTES
    + machines.ROUTES
    + commands.ROUTES
    + sessions.ROUTES
    + events.ROUTES
    + answers.ROUTES
    + watchdog.ROUTES
)
