# agent

The `tether` command-line tool and the two background jobs it installs on each Mac: the agent daemon and the watchdog. The agent polls core over HTTPS (heartbeat, command claims, events) and keeps one websocket to the panel for the live terminal and chat. It watches the Claude Code sessions on the Mac (in tmux), forwards their state and receives input. The watchdog is a second process with its own launchd job that restarts a hung agent and carries owner commands (start, stop, restart, update) to it.

`tether` and `wm` are the same entry point (`wm_agent.cli:main`). Python 3.13, with `websockets` and `psutil`.

## Run locally

```sh
cd agent
uv sync
uv run tether --help
uv run tether --version
```

Installing and pairing a Mac is a user task, described in [docs/guides/install.md](../docs/guides/install.md). Do not run `tether install` while developing: it writes to `~/.claude` and `~/Library/LaunchAgents`.

The commands:

| Command | What |
|---|---|
| `pair`, `join` | connect this Mac to the platform |
| `install` | write the hooks and the LaunchAgents |
| `agent`, `watchdog` | the two daemons; launchd runs them |
| `hook` | run by Claude Code's hooks |
| `run`, `ask`, `report`, `meta` | start and talk to a tracked session |
| `status`, `doctor`, `ctl`, `config`, `tools`, `accounts`, `machine` | inspect and control the install |

Each command's options are in [docs/reference/cli.md](../docs/reference/cli.md) and in `tether <command> --help`.

## Test

Tests never touch the real machine. A fixture redirects the config and state directories, and `tmux`, `cswap`, `claude` and `launchctl` are fakes.

The tests that drive a real tmux server need a private socket whose name starts with `wm-test-`; the run fails without it. Name your own:

```sh
cd agent
WM_TEST_TMUX_SOCKET=wm-test-agent uv run pytest tests -q --ignore=tests/integration
```

The integration tests in `tests/integration` start a real core, a real panel and a fake `claude` against Postgres. They also read these variables, and they need a database as described in [core/README.md](../core/README.md#test):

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
| `wm_agent/hook.py`, `templates/hook_fast.sh` | Claude Code hooks |
| `wm_agent/run.py`, `tmux.py`, `pane.py`, `transcript.py`, `attribution.py`, `forkcut.py` | sessions in tmux; `forkcut.py` cuts a transcript for a fork from a chosen message |
| `wm_agent/install.py`, `templates/*.plist`, `launcher.py` | the install and the LaunchAgents |
| `wm_agent/keepawake.py`, `power.py`, `lidguard.py`, `bundle.py` | keep awake, the heartbeat's power state, remote access, the agent inside Tether.app |
| `wm_agent/config.py`, `paths.py`, `statefile.py` | config and state files |
| `wm_agent/cswap.py`, `accounts_cli.py`, `tools.py` | cswap accounts and the tools the agent uses |
| `tests/`, `tests/integration/` | unit and integration suites |

State lives in `~/.local/state/workflow-murygin` and config in `~/.config/workflow-murygin` (override with `WM_STATE_DIR` and `WM_CONFIG_DIR`).

## Related docs

- [docs/guides/install.md](../docs/guides/install.md) - install, pair, update
- [docs/reference/cli.md](../docs/reference/cli.md) - every command
- [docs/reference/configuration.md](../docs/reference/configuration.md) - config and files
- [docs/reference/protocol.md](../docs/reference/protocol.md) - agent to core
- [docs/sessions.md](../docs/sessions.md) - how a session lives
