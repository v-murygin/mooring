# core

The Mooring platform's HTTP API and the only component that talks to Postgres. The panel, the Telegram bot and the agents on each Mac reach the data over HTTP. core also runs the scheduler (recurring and one-off schedules, the delivery outbox, the watchdog checks).

core is a standard-library HTTP server (`wm_core/http.py`) with two dependencies: `psycopg` and `cryptography`. It is not FastAPI. It applies `db/schema.sql` to the database at start, retrying while the database comes up. It encrypts exactly one column, `telegram_bot.token_enc`, with `WM_SECRET_KEY`, in `wm_core/secrets.py` only.

## Run locally

You need Python 3.13, [uv](https://docs.astral.sh/uv/) and a Postgres 17 database.

```sh
cd core
uv sync
WM_DATABASE_URL=postgresql://postgres:test@127.0.0.1:5432/postgres \
WM_PANEL_TOKEN=panel-token \
WM_TELEGRAM_TOKEN=telegram-token \
WM_PANEL_PUBLIC_URL=http://127.0.0.1:8080 \
uv run python -m wm_core.main
```

Then check it:

```sh
curl http://127.0.0.1:8000/api/health
```

Without the four required variables the process prints `missing required env: ...` and exits with status 1.

| Variable | Required | Meaning |
|---|---|---|
| `WM_DATABASE_URL` | yes | Postgres DSN |
| `WM_PANEL_TOKEN` | yes | bearer token the panel presents |
| `WM_TELEGRAM_TOKEN` | yes | bearer token the Telegram bot presents |
| `WM_PANEL_PUBLIC_URL` | yes | the panel's public URL, for the "Open in panel" links of notices |
| `WM_TZ` | no | the owner's IANA time zone, default `UTC` |
| `WM_SECRET_KEY` | no | 32 bytes, base64url; without it core cannot keep a bot token |
| `WM_CORE_HOST` | no | bind address, default `127.0.0.1` (the Docker image sets `0.0.0.0`) |
| `WM_CORE_PORT` | no | port, default `8000` |
| `WM_SCHEMA_PATH` | no | schema file to apply, default `db/schema.sql` in the repo (the image sets `/app/schema.sql`) |

Every variable of every component is listed in [docs/reference/configuration.md](../docs/reference/configuration.md).

## Test

Tests that need Postgres fail, never skip, when `WM_TEST_DSN` is unreachable. Start a throwaway database first (this needs Docker):

```sh
scripts/test_db.sh start wm-core-pg 55432
cd core
WM_TEST_DSN=postgresql://postgres:test@127.0.0.1:55432/postgres uv run pytest tests -q
../scripts/test_db.sh stop wm-core-pg 55432
```

Run one file with `uv run pytest tests/<file>.py -q`.

## Lint

```sh
cd core
uv run ruff check wm_core tests
```

Line length is 100.

## Build

The Docker image builds from the repo root:

```sh
docker build -f core/Dockerfile -t mooring-core .
```

It installs the locked dependencies, copies `wm_core` and `db/schema.sql`, runs as a non-root user and listens on 8000. The container health check requests `/api/health`.

## Layout

| Path | What |
|---|---|
| `wm_core/main.py` | entry point: env check, schema apply, API server and scheduler threads |
| `wm_core/api.py`, `wm_core/http.py` | routes and the HTTP server |
| `wm_core/db.py`, `../db/schema.sql` | connection and the schema |
| `wm_core/sessions.py`, `machines.py`, `joins.py`, `commands.py` | sessions, machines, pairing and commands |
| `wm_core/scheduler.py`, `schedules.py`, `recurrence.py` | schedules |
| `wm_core/outbox.py`, `deliveries.py`, `notify.py`, `push.py`, `presence.py` | notifications and their delivery |
| `wm_core/telegram_bot.py`, `telegram_chats.py`, `secrets.py` | the bot's stored token and chats |
| `wm_core/telegram_topics.py` | the Telegram topic of each session per chat |
| `wm_core/redact.py` | hides secret-like text in session text before it is stored or sent |
| `tests/` | pytest suite |

## Related docs

- [docs/architecture.md](../docs/architecture.md) - how the components fit together
- [docs/security.md](../docs/security.md) - tokens and their scopes, `WM_SECRET_KEY`
- [docs/deploy.md](../docs/deploy.md) - running core on a server
- [docs/reference/protocol.md](../docs/reference/protocol.md) - the agent protocol
