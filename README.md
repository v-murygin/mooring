# workflow-murygin

workflow-murygin starts, watches, chats with, types into, stops and resumes Claude Code sessions on every paired Mac, from a panel or Telegram.

```
core/            HTTP API + scheduler, the only Postgres client
telegram/        outbox delivery + bot front
panel/wm_panel/  FastAPI shim + terminal/chat relay
panel/web/       React SPA
agent/           uv project: the `wm` CLI, agent daemon, watchdog
db/schema.sql    fresh schema, additive from day one
scripts/test_db.sh
tests/           repo-wide checks
```
