# workflow-murygin

workflow-murygin is one panel and a Telegram bot over the Claude Code sessions on every paired Mac and account. From either front the owner starts, watches, chats with, types into, stops and resumes sessions, answers their questions, and is told when one needs input, ends or is lost.

```
core/            HTTP API + scheduler, the only Postgres client
telegram/        outbox delivery + the Telegram bot front
panel/wm_panel/  FastAPI shim + terminal/chat relay
panel/web/       React SPA (Sessions, Machines, New session, Settings, Health)
agent/           uv project: the `wm` CLI, the agent daemon, the watchdog
db/schema.sql    the Postgres schema
scripts/test_db.sh   throwaway Postgres container for tests
tests/           repo-wide checks (the boundary test)
```

## Development quick start

Python 3.13 and `uv` for core, telegram, panel and agent; Node and `npm ci` in `panel/web`.

```bash
scripts/test_db.sh start wm-dev-pg 56200        # Postgres 17 in Docker; name must match ^wm-[a-z0-9-]+$
cd core && WM_TEST_DSN=postgresql://postgres:test@127.0.0.1:56200/postgres uv run pytest -q
scripts/test_db.sh stop wm-dev-pg 56200
```

The test command of every component, the lint and type checks and the repo rules are in [AGENTS.md](AGENTS.md).

## Where to read next

- [docs/deploy.md](docs/deploy.md) - the Coolify, GitHub and Cloudflare setup and the environment of each app.
- [docs/operations.md](docs/operations.md) - installing the agent on a Mac, pairing, updating, logs, troubleshooting.
- [docs/spike/results.md](docs/spike/results.md) - what was measured against a real Claude Code before the design was fixed.
- [panel/web/THIRD_PARTY.md](panel/web/THIRD_PARTY.md) and [agent/THIRD_PARTY.md](agent/THIRD_PARTY.md) - ported code and its licenses.
