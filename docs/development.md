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
| Xcode | `mac/`: Mooring.app and the WMKit package, which target macOS 15 or later |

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

- **Agent.** An autouse fixture in `agent/tests/conftest.py` gives every test a scratch `HOME`, `WM_CONFIG_DIR`, `WM_STATE_DIR` and `CLAUDE_CONFIG_DIR`, and puts fake `tmux`, `cswap`, `claude`, `launchctl`, `xcode-select`, `brew`, `uv`, `gh`, `pmset`, `caffeinate` and `codesign` first on `PATH`. Each fake logs its argv to the file in `WM_FAKE_LOG`. Tests that need a real tmux take the `real_tmux` fixture, which requires `WM_TEST_TMUX_SOCKET` to start with `wm-test-`, puts the real tmux back on `PATH` and kills that private server at teardown. The only `codex app-server` in a test is `FakeCodex` (`agent/tests/fakes_codex.py`), an executable the test writes that replays a fixture and checks what the client sends against it. No test asks the network for a version or reads the Mac's battery.
- **Agent integration.** `agent/tests/integration` runs a real core on the test database, the real panel behind a test Cloudflare Access key, a real tmux on the socket named by `WM_IT_TMUX_SOCKET` (`wm-test-*` only), the assembled agent in a thread and a fake `claude` (`tests/integration/fake_claude.py`): a stream-json peer that plays a scenario when the bridge starts it with `-p` and answers the model probe, and a hook-firing external session otherwise. A fake `cswap` sits beside it, first on the PATH a pane gets, so a session pinned to an account never reaches a real cswap: it prints a listing the test names for `cswap list` and runs the fake `claude` for `cswap run <n> ... --`. A fake `codex` (`tests/integration/fake_codex.py`), built on the unit tests' Codex fake and its 0.151.0 recordings, serves every Codex process: a session's `codex app-server`, the probe and the one-shots; each Codex account is a folder under the test's own, with its sign-in in a file the fake reads, and its threads in that folder. A fake `hermes` (`tests/integration/fake_acp.py`), built on the unit tests' ACP fake and the Hermes fixtures, serves every ACP process the same way: a session's `hermes acp`, the probe and a history read's one-shot `session/load`, with its sessions in a folder of the test's own. Every other agent the catalog probes (`codex`, `hermes`, `agy`, `opencode`) is shadowed on that PATH by a stand-in that exits 127, so no agent installed on the Mac runs in a test. A platform session's state directory is short (`short_state`), since a bridge socket path must fit macOS's 104-byte limit. Core and the panel run with their own interpreters, so `core/.venv` and `panel/.venv` must exist (`uv sync` in each). Core binds port 0 and the fixture reads the port from core's own startup line. The panel's ports are handed out by the OS just before it starts, and a panel counts as up only while it runs and its own log names both ports, so a parallel run's server on the same port fails the fixture instead of serving the test.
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

## Testing the agents

No test runs a real `claude`, `codex`, `hermes`, `agy` or `opencode`. Each protocol has a fake, and each CLI's real protocol is kept as recorded fixtures.

- **One fake per protocol**, in `agent/tests`, each driven by a script of what to send and what to expect. `fakes_claude.py` is a scripted Claude stream-json peer that runs no process. `fakes_codex.py` writes an executable `codex app-server`, and `fakes_acp.py` an executable `<program> acp` for every ACP agent: each replays a fixture on its stdio and compares what the client sends with the recorded line as JSON. `codex_peer.py` and `acp_peer.py` drive an adapter with a fixture the same way. The integration tests' stand-in agents are described under [test isolation](#test-isolation).
- **Recorded, redacted fixtures per CLI version.** The fixtures are sessions of the real CLI at the version Mooring pins, with ids, paths, accounts and keys redacted, replayed against the adapter: Codex 0.151.0, agy 1.5.25 and OpenCode 2.4.5 are recordings, Hermes 0.23.4 is written by hand. Claude's are Claude Code transcripts under `agent/tests/fixtures/claude/transcripts`, and the lines of the stream-json peer follow what Claude 2.1.337 writes, trimmed to the fields the adapter reads, with ids, paths and the account replaced. A new CLI version is recorded again in a folder of its own, so a changed protocol breaks the adapter's tests, not a session.
- **The recorder.** `mooring dev record` writes a fixture and `mooring dev redact` redacts one again; [Recording an agent's protocol](#recording-an-agents-protocol) has the commands and the leak checks.
- **The Codex schema.** The experimental JSON schema of the pinned `codex app-server` is kept beside its fixtures, with its version, and every fixture line is checked against it.
- **The bridge.** `agent/tests/test_bridge.py` runs the bridge in a real tmux pane on a private `wm-test-*` socket with a fake child: the replay after a client disconnects, the acknowledgement window, the overflow and its gap, the exit status and the stop.
- **Core.** `core/tests/test_states.py` checks the `agent.*` rules of the state machine against the order rules in [Invariants](architecture.md#invariants), and `core/tests/test_events.py` and `test_sessions.py` apply the events to the test database.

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
   WM_PANEL_PUBLIC_URL=http://127.0.0.1:8080 \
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
   uv run python ../agent/tests/integration/panel_launcher.py /tmp/mooring-dev-assertion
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

To see an agent work against this stack, run the agent integration tests ([above](#test-isolation)). A `mooring` paired by hand on your Mac uses your real `~/.config`, `~/.claude` settings, LaunchAgents and tmux, which is what the tests avoid.

## The web app against a backend

The Vite dev server (`npm run dev`, port 5173) has no proxy: the app calls `/_api/...` and opens its sockets on its own origin, so on 5173 every request fails. It is useful for layout work only. To see real data, rebuild with `npm run build` after a change and reload the panel from the local stack above.

Every request to the panel needs the assertion in the `cf-access-jwt-assertion` header. A browser does not send it by itself, so add it with a request-header extension scoped to `http://127.0.0.1:8080`, using the contents of the assertion file. From a shell:

```bash
A=$(cat /tmp/mooring-dev-assertion)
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

## Recording an agent's protocol

The agent's tests replay what each agent CLI really sends, recorded at the CLI version Mooring pins and kept in `agent/tests/fixtures/<agent>/<version>/`, one fixture per case, beside that version's protocol schema where the CLI has one. For Codex only one schema file is kept per version, `schema/codex_app_server_protocol.schemas.json` from `codex app-server generate-json-schema --experimental --out <dir>`, the experimental schema, since the adapter and the one-shot reads initialize with the experimental API: it holds every definition, and the tests check each fixture line against it; the other files that command writes are left out. The tests run only fakes, so a recording is made by hand on a Mac where the CLI is installed and signed in, in a throwaway git repository, with [`mooring dev record`](reference/cli.md#mooring-dev):

```bash
cd agent
uv run mooring dev record --out tests/fixtures/codex/0.151.0/turn-command-approvals.jsonl \
  --script tests/fixtures/codex/record/turn-command-approvals.jsonl \
  --set cwd=/tmp/throwaway-repo --set model=gpt-5.5-codex \
  --agent codex --cli-version 0.151.0 --ignore-key clientInfo -- codex app-server
```

Each script in `agent/tests/fixtures/codex/record/` names the fixture it records and the `--set` values it needs in its first lines. The turn scripts use the Mooring mode pairs (`ask` is `untrusted` with `workspace-write`) and decline any approval they do not wait for; `turn-question` runs its turn in Codex's `plan` collaboration mode, the only one in which Codex asks a question. The recorder redacts what it writes (emails, home paths, the login name, the Mac's host name and the repository's git author, credentials, account, thread and session ids) and writes the fixture readable by its owner only; read the fixture before committing it, and redact again with extra patterns if something personal is left: `uv run mooring dev redact <fixture> --redact '<regex>'`. `tests/test_codex_fixtures.py` checks every line against the schema and fails, by patterns of its own, on an email, a home path, a credential, the login name, this Mac's host name or a word the header's `redacted_sha256` names. A new CLI version gets a new folder named by its version, a new schema and new recordings; the old folder goes once the adapter moves to the new version.

The ACP agents (Hermes, agy and OpenCode, one adapter and a profile each) are recorded the same way, one folder per agent and version, `agent/tests/fixtures/acp/<agent>/<version>/`, with the scripts in `agent/tests/fixtures/acp/record/<agent>/`. ACP has no schema file to keep: the tests check every line as JSON-RPC 2.0 against the method names, tool kinds, option kinds and stop reasons of the [ACP schema](https://agentclientprotocol.com/protocol/schema). Each agent has the same eight fixtures: a file edit approved, one denied, a cancel with a permission request open, a failed turn, a shell command in the strictest mode (whether the agent asks first), `session/list` filtered to the throwaway folder then `session/load` and its replay, `session/set_config_option` for mode, model and effort where the agent offers it, and `session/set_mode` (what an agent that offers modes that way answers, and its `current_mode_update`). A script names its fixture and its `--set` values in its first lines, and a session list is always filtered to `${cwd}`, so no title of a real conversation is recorded. The config ids a script sets (`--set mode_id=...`, `--set model_id=...`, `--set effort_id=...`) and the permission option ids (`--set allow=...`, `--set deny=...`) belong to the agent: read the ids from the `configOptions` of a first `session/new` answer (the option whose `category` is `mode`, `model` or `thought_level`) and the option ids from the `session/request_permission` the agent raises. An agent that offers its modes through `session/set_mode` takes the `session/set_mode` step of the `set-mode` script in place of each script's mode step, with the same value.

The turn scripts that need a permission request (an edit approved or denied, a cancel, and a shell command in its strictest mode) set the asking mode first, so a recording never waits for a request an agent in its default mode does not raise. A request the script does not wait for (agy may ask twice for the same file in one turn) is answered by an `$auto` step, whose answer takes the `--set` values and carries `"jsonrpc": "2.0"` when the request does; OpenCode takes an answer without it as a refusal.

agy 1.5.25 is recorded from the throwaway folder itself (`cd` there first), since agy runs a shell command in its own working directory, not the session's `cwd`. Its turn scripts set `thought_level` to `low` first (step id 30), to keep a recording cheap. Its values:

```bash
--set mode_id=mode --set mode_ask=default --set mode_strict=default --set mode_other=plan \
  --set allow=allow --set deny=deny --set model_id=model --set model=gemini-4-hydrogen \
  --set effort_id=thought_level --set effort=low --set bad_model=gemini-2.0-flash
```

OpenCode 2.4.5 never raises a permission request with its default permissions: edits and shell commands run unasked, whatever its `mode`. It asks only when its config sets them to `ask`, so it is recorded with a config file of its own named in `OPENCODE_CONFIG` (the inline `OPENCODE_CONFIG_CONTENT` is not read by 2.4.5), the file holding `{"permission":{"edit":"ask","bash":"ask"}}`, and the argv `env OPENCODE_CONFIG=<file> opencode acp`. Its default model is a free one, and the recordings use free models too. Its values:

```bash
--set mode_id=mode --set mode_ask=build --set mode_strict=build --set mode_other=plan \
  --set allow=once --set deny=reject --set model_id=model \
  --set model=opencode/deepseek-v4.1-flash-free --set effort_id=effort --set effort=default \
  --set bad_model=openai/gpt-6.2-sol
```

Neither records a failed turn: agy refuses a model it does not list at `session/set_config_option` (-32602), and OpenCode serves the model the script names. A test that needs a failed turn of theirs builds the agent's error answer by hand and says so.

A cancel is recorded in the order the protocol needs, and the fake enforces it: the client sends `session/cancel`, then answers each open `session/request_permission` with `cancelled`, and the agent's `session/prompt` answer (`stopReason: "cancelled"`) comes last. OpenCode also sends `$/cancel_request` for its own request once it is answered: ACP's protocol-level cancel, which the fixture checks accept from either side and the adapter ignores.

```bash
cd agent
uv run mooring dev record --out tests/fixtures/acp/hermes/0.23.4/turn-edit-approved.jsonl \
  --script tests/fixtures/acp/record/hermes/turn-edit-approved.jsonl \
  --set cwd=/tmp/throwaway-repo --set mode_id=edit_approval_policy --set mode_ask=ask \
  --set allow=allow_once --agent hermes --cli-version 0.23.4 \
  --ignore-key clientInfo -- hermes acp
```

Record the turn fixtures before `session-load`, so the throwaway folder holds the sessions it lists. The agy and OpenCode fixtures are recordings. The Hermes fixtures are written by hand from the ACP schema and what a Hermes session sends, because no Hermes recording exists, and start with a `# Hand-written` line; what `session/new` emits is `available_commands_update`, `session_info_update`, `config_option_update` and `usage_update`, and the fixtures follow it. `test_every_fixture_is_a_recording` is skipped, with the file named in the reason, only for a Hermes fixture that starts so; a recording replaces each file. A hand-written fixture never shows a gated shell command: its `turn-shell` raises no `session/request_permission` for an `execute` tool call, and a profile's `gates_commands` is `true` only when `shows_command_gate` (`tests/fakes_acp.py`) holds for its `turn-shell` fixture, a recording with such a request (agy's and OpenCode's).

The leak check is the Codex one (`tests/fixture_leaks.py`). `tests/fakes_acp.py` replays a fixture as `<program> acp` on the Codex replay and adds two rules: the recorded `cwd` is replaced by the one given to `FakeAcp(..., cwd=...)` before the comparison, so a client that leaves it out or sends another is a mismatch, and a prompt's `text` is required but its value is not compared. Only `clientInfo` is ignored.

## Issues and labels

The backlog is GitHub Issues on [v-murygin/mooring](https://github.com/v-murygin/mooring/issues). These labels are in use:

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
