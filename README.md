# Tether

Tether is one panel and a Telegram bot over the Claude Code sessions on every paired Mac and account. From either front the owner starts, watches, chats with, types into, stops and resumes sessions, answers their questions, and is told when one needs input, ends or is lost.

What it does:

- Start, resume, stop and fork sessions (also in their own git worktree, removed automatically a day after they end when clean), and archive the finished ones.
- Chat with a session and type into its terminal; send images and files from the phone; see its git Changes; switch its permission mode live and change its model by a confirmed restart; read its context gauge and todo bar; autocomplete `/` commands, skills and `@` files.
- Be told in Telegram and, optionally, by web push on the phone when a session needs input, ends or is lost; see which sessions are unread; keep drafts per session; Mermaid diagrams in the chat; a Cmd+K palette and shortcuts.
- Scheduled sessions on a recurrence, with catch-up for a sleeping Mac.
- Offline-machine help with the exact commands to run.
- Tether for Mac, a menu bar app per machine (the web front is Tether Panel): the agent's health and connection at a glance, Start, Stop and Restart without the panel, keep-awake while sessions run, tool checks, installs and updates, the active account, renaming, connecting without a code, its own updates, and pairing from a panel link.

```
core/            HTTP API + scheduler, the only Postgres client
telegram/        outbox delivery + the Telegram bot front
panel/wm_panel/  FastAPI shim + terminal/chat relay
panel/web/       React SPA (Sessions, Machines, Schedules, New session, Settings, Health)
agent/           uv project: the `tether` CLI (also installed as `wm`), the agent daemon, the watchdog
mac/             the Mac menu bar app (Xcode project + the WMKit Swift package)
db/schema.sql    the Postgres schema
scripts/test_db.sh   throwaway Postgres container for tests
scripts/build_mac_app.sh   the Mac app's signed and notarized release build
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
