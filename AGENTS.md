# AGENTS.md

Mooring runs and watches coding agent sessions (Claude Code, Codex, Hermes Agent, Antigravity CLI, OpenCode and your own ACP agents) on your Macs from a web panel and a Telegram bot.
People start at [README.md](README.md); every doc is listed in [docs/README.md](docs/README.md).
This file is the only agent instruction file in the repository.

## Components

Read a component's README before you change, run or test code there; it has the exact commands.

- `core/` - HTTP API and scheduler, the only Postgres client: [core/README.md](core/README.md)
- `agent/` - the `mooring` CLI, the launchd agent and the watchdog: [agent/README.md](agent/README.md)
- `panel/` - FastAPI shim and socket relay: [panel/README.md](panel/README.md); the web app in `panel/web/`: [panel/web/README.md](panel/web/README.md)
- `telegram/` - the bot and notification delivery: [telegram/README.md](telegram/README.md)
- `mac/` - Mooring.app, the WMKit package and the agent launcher: [mac/README.md](mac/README.md)
- `db/schema.sql` - the Postgres schema; core applies it at start
- `tests/` - repo-wide checks: boundary, names, versions, docs

How the parts talk: [docs/architecture.md](docs/architecture.md). Local runs, the test database and the test isolation: [docs/development.md](docs/development.md).

## Always

- Only core talks to Postgres; telegram, panel and agent reach it over HTTP.
- Tests never touch the real machine: not `~/.claude`, `~/.local/bin`, `~/Library/LaunchAgents`, `~/.config/workflow-murygin`, `~/.local/state/workflow-murygin`, cswap state or the default tmux socket. Real tmux runs only on a private `wm-test-*` socket; `tmux`, `cswap`, `claude` and `launchctl` are fakes.
- Swift tests run fakes only: wm, gh, hdiutil, spctl, ditto, the code checker and the AppleScript runner; never the real ones, launchctl or codesign.
- A test that needs Postgres errors when `WM_TEST_DSN` is unreachable; it never skips.
- A change to behaviour, a command, config or an API updates its doc in the same commit.

## Ask first

- Schema changes in `db/schema.sql`.
- Release steps ([docs/release.md](docs/release.md)), deploys, and anything that touches production or a real Mac's agent, LaunchAgents, tmux, `pmset` sleep settings or its sudoers rule.

## Never

- Secrets in code, docs, fixtures, logs or Postgres rows, other than sha256 columns and the one encrypted column `telegram_bot.token_enc`; only `core/wm_core/secrets.py` encrypts or decrypts. Why: [docs/security.md](docs/security.md).
- Log, store or send prompts, an agent's protocol lines or transcript content; a hook record and an agent event carry only allowlisted fields. The one piece of a conversation core keeps is the title the agent gave it (`agent.title`), never a prompt.
- Run `claude` or `cswap` in a test.
- Edit `mac/` while `mac/Mooring.xcodeproj` is open in Xcode: Xcode writes its own copy of the project file over yours.
- Add a CLAUDE.md or CLAUDE.local.md; this file is the only agent file.
- AI attribution lines in commits.

## Done means

1. The targeted tests of what you changed, with the commands in the component README.
2. The repo-wide checks pass: `uv run --with pytest pytest tests/ -q` (boundary, names, versions, docs).
3. The lint and type check of each component you touched pass (component README).

## Test database

```bash
scripts/test_db.sh start wm-<name>-pg <port>   # Postgres 17 in Docker; the name matches ^wm-[a-z0-9-]+$
scripts/test_db.sh stop wm-<name>-pg <port>
```

DSN: `postgresql://postgres:test@127.0.0.1:<port>/postgres`, passed as `WM_TEST_DSN`.

## Conventions no tool enforces

- Short dash `-` only, never an en or em dash, in code as in docs.
- No Prettier anywhere: it rewrites whole files.
- Docs describe the product as it is, in present tense; no history.
- Name guards: new text never names the predecessor project or the owner; the `tests/test_names.py` allowlists only shrink.
- Backlog and labels: [docs/development.md](docs/development.md#issues-and-labels).
