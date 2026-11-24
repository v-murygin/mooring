# Development

How to set up the repository, run the tests, run the server side on your own Mac and work on the web app against a real backend. Each component's README has its exact test, lint and build commands; this page covers what spans components. The rules for coding agents are in [AGENTS.md](../AGENTS.md).

## Prerequisites

| Tool | Used by |
|---|---|
| macOS | the agent and the Mac app; the server side also runs on Linux in Docker |
| Python 3.13 and [uv](https://docs.astral.sh/uv/) | core, panel, telegram, agent and the repo-wide checks |
| Node.js 22 and npm | the web app in `panel/web/` (the panel image builds it with `node:22-alpine`) |
| Docker | the throwaway Postgres for tests ([below](#the-test-database)) |
| tmux | the agent tests that drive a real tmux on a private socket |
| Xcode | `mac/`: Tether.app and the WMKit package, which target macOS 15 or later |

Install each component's dependencies once:

```bash
(cd core && uv sync)
(cd panel && uv sync)
(cd telegram && uv sync)
(cd agent && uv sync)
(cd panel/web && npm ci)
```

## Components and their docs

| Component | Needs Postgres for tests | Commands |
|---|---|---|
| core | yes, `WM_TEST_DSN` | [core/README.md](../core/README.md) |
| agent | only `agent/tests/integration` | [agent/README.md](../agent/README.md) |
| panel | no | [panel/README.md](../panel/README.md) |
| panel/web | no | [panel/web/README.md](../panel/web/README.md) |
| telegram | no | [telegram/README.md](../telegram/README.md) |
| mac | no | [mac/README.md](../mac/README.md) |

The repo-wide checks run from the repository root and need no database:

```bash
uv run --with pytest pytest tests/ -q
```

They are:

- `tests/test_boundary.py` - forbidden names in any file, tracked or not, and the guards on what the Mac app and core may call or store.
- `tests/test_names.py` - the old project name and the owner's name outside a short allowlist that only shrinks.
- `tests/test_versions.py` - the five versions (four `pyproject.toml` files and `mac/Config/Version.xcconfig`) are equal, and the launcher's code requirement is the same string in the agent, the app and the build script.
- `tests/test_docs.py` - links resolve, every docs page is in the [index](README.md), the paths in `AGENTS.md` exist, no long dashes or process words, and every `WM_*` variable the code reads is in [configuration.md](reference/configuration.md).

## The test database

`scripts/test_db.sh` runs a throwaway Postgres 17 container, one per person or agent, with its data on a tmpfs:

```bash
scripts/test_db.sh start wm-dev-pg 56200    # run or resume it, wait until it is ready
scripts/test_db.sh status wm-dev-pg         # running | stopped | absent
scripts/test_db.sh stop wm-dev-pg           # remove it and its volumes
```

The container name must match `^wm-[a-z0-9-]+$`, so the script can only touch this repository's containers; any other name exits with status 2. The DSN is:

```text
postgresql://postgres:test@127.0.0.1:<port>/postgres
```

Pass it as `WM_TEST_DSN`. A test that needs the database errors when `WM_TEST_DSN` is unset or unreachable; it never skips, because a skipped suite reads green.

## Test isolation

No test touches the real machine.

- **Agent.** An autouse fixture in `agent/tests/conftest.py` gives every test a scratch `HOME`, `WM_CONFIG_DIR`, `WM_STATE_DIR` and `CLAUDE_CONFIG_DIR`, and puts fake `tmux`, `cswap`, `claude`, `launchctl`, `xcode-select`, `brew`, `uv`, `gh`, `pmset`, `caffeinate` and `codesign` first on `PATH`. Each fake logs its argv to the file in `WM_FAKE_LOG`. Tests that need a real tmux take the `real_tmux` fixture, which requires `WM_TEST_TMUX_SOCKET` to start with `wm-test-`, puts the real tmux back on `PATH` and kills that private server at teardown. No test asks the network for a version or reads the Mac's battery.
- **Agent integration.** `agent/tests/integration` runs a real core on the test database, the real panel behind a test Cloudflare Access key, a real tmux on the socket named by `WM_IT_TMUX_SOCKET` (`wm-test-*` only), the assembled agent in a thread and a fake `claude` that fires hooks. Core and the panel run with their own interpreters, so `core/.venv` and `panel/.venv` must exist (`uv sync` in each). Core binds port 0 and the fixture reads the port from core's own startup line. The panel's ports are handed out by the OS just before it starts, and a panel counts as up only while it runs and its own log names both ports, so a parallel run's server on the same port fails the fixture instead of serving the test.
- **Mac.** The WMKit tests run fake wm, gh, hdiutil, spctl and ditto, a fake code checker and a fake AppleScript runner; never launchctl or codesign.

A full agent run, unit and integration, on a private socket and a test database:

```bash
scripts/test_db.sh start wm-dev-pg 56200
cd agent
WM_TEST_DSN=postgresql://postgres:test@127.0.0.1:56200/postgres \
WM_TEST_TMUX_SOCKET=wm-test-dev \
WM_IT_TMUX_SOCKET=wm-test-dev-it \
uv run pytest tests -q
```

## Run the server side locally

Core, the panel and the web app run on your Mac against the test database. Run each in its own terminal, from the repository root.

1. Postgres:

   ```bash
   scripts/test_db.sh start wm-dev-pg 56200
   ```

2. Core on `127.0.0.1:8000`. It applies `db/schema.sql` at start. The two tokens are any strings, but the panel and the bot must present the same ones:

   ```bash
   cd core
   WM_DATABASE_URL=postgresql://postgres:test@127.0.0.1:56200/postgres \
   WM_PANEL_TOKEN=dev-panel-token \
   WM_TELEGRAM_TOKEN=dev-telegram-token \
   uv run python -m wm_core.main
   ```

   Check it with `curl http://127.0.0.1:8000/api/health`.

3. The web app, built into `panel/web/dist`:

   ```bash
   cd panel/web && npm run build
   ```

4. The panel on `127.0.0.1:8080`, behind a local test Access key. The panel refuses every browser path that lacks a valid Cloudflare Access assertion, and it has no switch to turn that off. The integration tests' launcher, `agent/tests/integration/panel_launcher.py`, makes a throwaway RSA key, points the panel's Access check at it, writes one signed assertion (valid for an hour) to the file you name, and then runs the panel exactly as its image does:

   ```bash
   cd panel
   PYTHONPATH=. \
   WM_CORE_URL=http://127.0.0.1:8000 \
   WM_PANEL_TOKEN=dev-panel-token \
   WM_TELEGRAM_TOKEN=dev-telegram-token \
   WM_PANEL_PUBLIC_URL=http://127.0.0.1:8080 \
   WM_ACCESS_TEAM_DOMAIN=dev.example.invalid \
   WM_ACCESS_AUD=dev-aud \
   uv run python ../agent/tests/integration/panel_launcher.py /tmp/tether-dev-assertion
   ```

   Run it from `panel/`: the panel serves the app from `web/dist` relative to its working directory. `WM_PANEL_PUBLIC_URL` must be the URL you open, because the panel refuses a state-changing request or a socket whose `Origin` differs. The team domain and audience can be any values; the launcher signs for them.

5. Telegram is optional. It needs a real bot, saved in the panel's Settings or seeded with `WM_TELEGRAM_BOT_TOKEN` and `WM_TELEGRAM_CHAT_ID`; without one it runs and waits for a bot:

   ```bash
   cd telegram
   WM_CORE_URL=http://127.0.0.1:8000 \
   WM_TELEGRAM_TOKEN=dev-telegram-token \
   WM_PANEL_INTERNAL_URL=http://127.0.0.1:8001 \
   WM_PANEL_PUBLIC_URL=http://127.0.0.1:8080 \
   uv run python -m wm_telegram.main
   ```

Stop core, the panel and the bot with Ctrl-C, then remove the database with `scripts/test_db.sh stop wm-dev-pg`.

To see an agent work against this stack, run the agent integration tests ([above](#test-isolation)). A `tether` paired by hand on your Mac uses your real `~/.config`, `~/.claude` settings, LaunchAgents and tmux, which is what the tests avoid.

## The web app against a backend

The Vite dev server (`npm run dev`, port 5173) has no proxy: the app calls `/_api/...` and opens its sockets on its own origin, so on 5173 every request fails. It is useful for layout work only. To see real data, rebuild with `npm run build` after a change and reload the panel from the local stack above.

Every request to the panel needs the assertion in the `cf-access-jwt-assertion` header. A browser does not send it by itself, so add it with a request-header extension scoped to `http://127.0.0.1:8080`, using the contents of the assertion file. From a shell:

```bash
A=$(cat /tmp/tether-dev-assertion)
curl -H "cf-access-jwt-assertion: $A" http://127.0.0.1:8080/_api/sessions
curl -X POST -H "cf-access-jwt-assertion: $A" -H "Origin: http://127.0.0.1:8080" \
     -H "Content-Type: application/json" -d '{"name": "dev-mac"}' \
     http://127.0.0.1:8080/_api/machines
```

What the panel answers:

| Request | Answer |
|---|---|
| any path but `/healthz` and `/ws/agent`, no assertion | 403 `access_required` |
| `POST`, `PUT`, `PATCH` or `DELETE` with another `Origin` | 403 `bad_origin` |
| `/_api/...` while core is down | 502 `core unreachable` |
| `/healthz` | 200 `{"ok": true}`, never asks core |

The assertion expires after an hour; restart the panel for a new one.

## Issues and labels

The backlog is GitHub Issues on [v-murygin/tether](https://github.com/v-murygin/tether/issues). These labels are in use:

| Label | Means |
|---|---|
| `idea` | A feature or improvement to consider |
| `to-think` | An open question to think through and decide before any work |
| `bug` | Something does not work |
| `enhancement` | A new feature or request |
| `documentation` | Improvements or additions to the docs |
| `now` | Priority tier: the current wave |
| `next` | Priority tier: the wave after the current one |
| `later` | Priority tier: agreed, deferred with no date |

A triaged issue carries one tier. List a tier with `gh issue list --label now`.

## Conventions

The rules every change follows (one Postgres client, test isolation, secrets, short dashes, no Prettier, name guards, docs updated in the same commit) are in [AGENTS.md](../AGENTS.md). Python is formatted for ruff; each `pyproject.toml` sets the line length.
