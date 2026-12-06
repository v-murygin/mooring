# Tether

Tether runs and watches coding agent sessions on your Macs from a web panel and a Telegram bot: Claude Code, Codex, Hermes Agent, Antigravity CLI (agy), OpenCode and any other agent you add that speaks the Agent Client Protocol (ACP). Each Mac runs an agent that runs its sessions headless in tmux, speaks each agent's own protocol with them (Claude Code's stream-json, `codex app-server`'s JSON-RPC, the Agent Client Protocol of `<agent> acp`) and reports to a small self-hosted server. From a browser or a phone you start, watch, chat with, answer and stop those sessions, and you are told when one needs input, ends or is lost.

What it does:

- Starts, resumes, stops and forks sessions on any paired Mac and account, also in their own git worktree, and archives finished ones; New session picks the agent the Mac reports (Claude Code, Codex, Hermes, agy, OpenCode or one you added) and, for Claude Code and Codex, one of the agent's accounts (a cswap account, a `CODEX_HOME` folder).
- Shows each session as a chat you prompt, answer and interrupt, with its git changes, context gauge and todo bar; takes images and files from the phone.
- Moves a conversation between the panel and the Mac as one session: Continue in panel takes over a `claude` started in a terminal, and Continue on the Mac hands a panel session to its Mac, opened from a Tether.app notice or `tether continue`.
- Tells you in Telegram, and optionally by web push, when a session needs input, ends or is lost; questions are answered from either place.
- Runs scheduled sessions on a recurrence, with catch-up for a Mac that was asleep.
- Ships Tether for Mac, a menu bar app that shows the agent's health and controls it without the panel.

## How it fits together

```mermaid
flowchart LR
  owner(["Owner: browser or phone"])
  tgapi(["Telegram Bot API"])
  pushsvc(["Browser push service"])
  access["Cloudflare Access"]

  subgraph server["Coolify server"]
    panel["panel<br/>web app, browser API, sockets"]
    core["core<br/>HTTP API, scheduler"]
    telegram["telegram<br/>bot, outbox delivery"]
    pg[("Postgres")]
  end

  subgraph mac["Each Mac"]
    app["Tether.app<br/>menu bar app"]
    agent["agent<br/>tether CLI, daemon, watchdog"]
    tmux["tmux sessions<br/>running claude -p, codex app-server or an agent's acp"]
  end

  owner --> access --> panel
  owner <--> tgapi
  panel --> core
  panel --> pushsvc
  telegram --> core
  telegram --> panel
  telegram <--> tgapi
  core --> pg
  agent -->|"/api, machine token"| core
  agent <-->|"/ws/agent socket"| panel
  agent --> tmux
  app -->|"tether CLI, JSON"| agent
```

Only core talks to Postgres. The panel, the bot and every agent reach it over HTTP with their own tokens. The full picture, with data flows and trust boundaries, is in [docs/architecture.md](docs/architecture.md).

## Components

| Path | What it is | README |
|---|---|---|
| `core/` | HTTP API and scheduler, the only Postgres client | [core/README.md](core/README.md) |
| `agent/` | The `tether` CLI, the launchd agent daemon and the watchdog | [agent/README.md](agent/README.md) |
| `panel/` | FastAPI shim that serves the web app and relays its API and sockets | [panel/README.md](panel/README.md) |
| `panel/web/` | The React web app, Tether Panel | [panel/web/README.md](panel/web/README.md) |
| `telegram/` | The Telegram bot and notification delivery | [telegram/README.md](telegram/README.md) |
| `mac/` | Tether.app, the WMKit Swift package and the agent launcher | [mac/README.md](mac/README.md) |
| `db/schema.sql` | The Postgres schema; core applies it at start | - |
| `scripts/` | `test_db.sh` (throwaway Postgres for tests), `build_mac_app.sh` (the Mac app release build), `build_agent_bundle.sh` and `embed_agent_bundle.sh` (the agent Tether.app carries) | - |
| `tests/` | Repo-wide checks: boundary, names, versions and docs | - |

## Quick start

To use Tether, the server side has to be deployed once ([docs/deploy.md](docs/deploy.md)). Then, on each Mac:

1. In the panel, open Machines > Add machine and copy the three commands it shows.
2. On Apple silicon, install Tether.app, which carries the agent; on an Intel Mac or without the app, install the agent with uv. Then pair it with the code and run `tether install`.

Every step, with the exact commands, is in [docs/guides/install.md](docs/guides/install.md).

To work on the code, start with [docs/development.md](docs/development.md).

## Documentation

All docs are listed in [docs/README.md](docs/README.md): guides for using Tether, deploy and release, concepts and reference. Coding agents read [AGENTS.md](AGENTS.md).

## Status

Version 0.13.1. The five component versions (agent, core, panel, telegram and the Mac app) move in lockstep, and `tests/test_versions.py` checks that they match. Releases are published on [GitHub Releases](https://github.com/v-murygin/tether/releases). Tether is a private project with a single owner; issues are tracked on GitHub ([labels](docs/development.md#issues-and-labels)).

## Third-party code

Ported code and fonts, with their licenses: [panel/web/THIRD_PARTY.md](panel/web/THIRD_PARTY.md) and [agent/THIRD_PARTY.md](agent/THIRD_PARTY.md).
