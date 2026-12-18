# agent

The `mooring` command-line tool and the two background jobs it installs on each Mac: the agent daemon and the watchdog. The agent polls core over HTTPS (heartbeat, command claims, events) and keeps one websocket to the panel, which carries the chat: the agent makes each conversation into neutral chat items, live from Claude's stream and from its transcripts, and sends them to the one browser that watches. It runs each platform session headless in tmux (`claude -p` behind a bridge), sends Claude the owner's prompts, decisions and interrupts, watches the sessions started by hand through Claude Code's hooks, and forwards their state. The watchdog is a second process with its own launchd job that restarts a hung agent and carries owner commands (start, stop, restart, update) to it.

`mooring` and `wm` are the same entry point (`wm_agent.cli:main`). Python 3.13, with `websockets` and `psutil`.

## Run locally

```sh
cd agent
uv sync
uv run mooring --help
uv run mooring --version
```

Installing and pairing a Mac is a user task, described in [docs/guides/install.md](../docs/guides/install.md). Do not run `mooring install` while developing: it writes to `~/.claude` and `~/Library/LaunchAgents`.

The commands:

| Command | What |
|---|---|
| `pair`, `join` | connect this Mac to the platform |
| `install` | write the hooks and the LaunchAgents |
| `agent`, `watchdog` | the two daemons; launchd runs them |
| `hook` | run by Claude Code's hooks |
| `ask`, `report`, `meta` | talk to the platform from inside a session |
| `status`, `doctor`, `ctl`, `config`, `tools`, `accounts`, `agents`, `machine` | inspect and control the install; `agents check` tests a command for `custom_agents` |
| `continue` | open a session handed over to this Mac in the terminal |
| `dev` | for development: record an agent CLI's protocol as a test fixture |

Each command's options are in [docs/reference/cli.md](../docs/reference/cli.md) and in `mooring <command> --help`.

## Test

Tests never touch the real machine. A fixture redirects the config and state directories, and `tmux`, `cswap`, `claude` and `launchctl` are fakes.

The tests that drive a real tmux server need a private socket whose name starts with `wm-test-`; the run fails without it. Name your own:

```sh
cd agent
WM_TEST_TMUX_SOCKET=wm-test-agent uv run pytest tests -q --ignore=tests/integration
```

The integration tests in `tests/integration` start a real core, a real panel, a fake `claude`, a fake `codex` and a fake ACP agent (`hermes`) against Postgres. They also read these variables, and they need a database as described in [core/README.md](../core/README.md#test):

| Variable | Meaning |
|---|---|
| `WM_TEST_DSN` | Postgres DSN (default port 56129) |
| `WM_IT_TMUX_SOCKET` | tmux socket, `wm-test-*`, required |

## Lint

```sh
cd agent
uv run ruff check wm_agent tests
```

Line length is 100.

## Layout

| Path | What |
|---|---|
| `wm_agent/cli.py` | the command table and usage text |
| `wm_agent/assemble.py`, `daemon.py`, `channel.py`, `forwarder.py` | the agent: HTTP to core, the websocket to the panel, event forwarding |
| `wm_agent/watchdog.py`, `ctl.py`, `control_lock.py` | the watchdog and owner commands |
| `wm_agent/hook.py`, `templates/hook_fast.sh` | Claude Code hooks, for external sessions |
| `wm_agent/tmux.py`, `transcript.py`, `attribution.py`, `forkcut.py` | sessions in tmux; `forkcut.py` cuts a transcript for a fork from a chosen message |
| `wm_agent/bridge.py` | the first process in a headless session's pane: it owns the agent process and serves its stdio on a socket |
| `wm_agent/shell.py` | the machine shell: a tmux client on a pty the agent owns, attached to `machine-shell` |
| `wm_agent/runtime.py`, `adapters/claude.py` | the daemon's side of each bridge: one adapter per session, `agent.*` events to the spool, live chat items to the chat, `prompt`, `decide` and `interrupt` frames to the agent |
| `wm_agent/adapters/registry.py` | each agent's adapter, launch, capabilities, modes, model probe and history reader; the runtime, the commands, the catalog and the chat look an agent up here |
| `wm_agent/chat.py`, `chat_frames.py`, `history.py` | the chat: a viewer's replay of the conversation as chat items through its agent's history reader, then the runtime's live items or what the reader still owes ([docs/reference/protocol.md](../docs/reference/protocol.md#chat)); the machine's past conversations, Claude's and Codex's |
| `wm_agent/chat_claude.py`, `wm_agent/codex_history.py`, `wm_agent/acp_history.py` | the history readers: Claude's transcript, replayed and tailed; Codex's thread from the running adapter or a one-shot `codex app-server`, and each Codex home's threads for the history list; an ACP agent's items from the running adapter or a one-shot `<agent> acp` with `session/load` |
| `wm_agent/chat_items.py` | the neutral chat item format: its constants, the check of an update and the cut of long text ([docs/reference/chat-items.md](../docs/reference/chat-items.md)) |
| `wm_agent/adapters/codex.py`, `adapters/codex_items.py` | the Codex adapter (`codex app-server`: turns, steering, approvals, questions, usage) and Codex's thread items as chat items ([docs/reference/chat-items.md](../docs/reference/chat-items.md#codex)) |
| `wm_agent/adapters/acp.py`, `adapters/acp_items.py` | the ACP adapter for Hermes, agy and OpenCode (one `<agent> acp` per session: prompts, permissions, cancel, config options, the agent's profile from `adapters/acp_profiles.py`) and its `session/update` notifications as chat items ([docs/reference/chat-items.md](../docs/reference/chat-items.md#acp)) |
| `wm_agent/adapters/codex_launch.py`, `wm_agent/codex_accounts.py` | Codex's launch (`codex app-server` in the account's `CODEX_HOME`, the API keys stripped), its model probe and version, and the heartbeat's Codex accounts, one per `codex_homes` folder |
| `wm_agent/adapters/classify.py` | an agent error's class (`limit`, `auth`, `transient`, `fatal`) from its text |
| `wm_agent/adapters/claude_items.py` | Claude's transcript entries and stream-json lines as chat items and facts, one converter for both ([docs/reference/chat-items.md](../docs/reference/chat-items.md#claude)) |
| `wm_agent/install.py`, `templates/*.plist`, `launcher.py` | the install and the LaunchAgents |
| `wm_agent/keepawake.py`, `power.py`, `lidguard.py`, `bundle.py` | keep awake, the heartbeat's power state, remote access, the agent inside Mooring.app |
| `wm_agent/config.py`, `paths.py`, `statefile.py` | config and state files |
| `wm_agent/cswap.py`, `accounts_cli.py`, `agents_cli.py`, `tools.py` | cswap accounts, `mooring agents check` and the tools the agent uses |
| `wm_agent/handoff.py` | the hand-over between the panel and the Mac: stopping a hand-started claude, the handoff record, `mooring continue` |
| `wm_agent/adapters/jsonrpc.py`, `wm_agent/oneshot.py` | JSON-RPC lines with or without the `jsonrpc` field (Codex, ACP), and a short-lived JSON-RPC child that reads models, accounts and threads |
| `wm_agent/devrecord.py` | `mooring dev record` and `mooring dev redact`: an agent CLI's stdio recorded and redacted as a fixture |
| `tests/`, `tests/integration/` | unit and integration suites |

State lives in `~/.local/state/workflow-murygin` and config in `~/.config/workflow-murygin` (override with `WM_STATE_DIR` and `WM_CONFIG_DIR`).

## Related docs

- [docs/guides/install.md](../docs/guides/install.md) - install, pair, update
- [docs/reference/cli.md](../docs/reference/cli.md) - every command
- [docs/reference/configuration.md](../docs/reference/configuration.md) - config and files
- [docs/reference/protocol.md](../docs/reference/protocol.md) - agent to core
- [docs/sessions.md](../docs/sessions.md) - how a session lives
