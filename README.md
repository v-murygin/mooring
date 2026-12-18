<p align="center">
  <img src="docs/assets/logo.png" width="128" height="128" alt="Mooring">
</p>

<h1 align="center">Mooring</h1>

<p align="center"><strong>Run and watch your coding agents on your own Macs, from a self-hosted web panel and a Telegram bot.</strong></p>

<p align="center">
  <a href="LICENSE"><img src="https://img.shields.io/badge/license-MIT-blue.svg" alt="License: MIT"></a>
  <img src="https://img.shields.io/badge/status-early-orange.svg" alt="Status: early">
  <img src="https://img.shields.io/badge/agents%20run%20on-macOS-lightgrey.svg" alt="Agents run on macOS">
  <img src="https://img.shields.io/badge/Claude%20Code-supported-d97757.svg" alt="Claude Code: supported">
  <img src="https://img.shields.io/badge/Codex-supported-111111.svg" alt="Codex: supported">
  <img src="https://img.shields.io/badge/ACP-supported-6e56cf.svg" alt="ACP: supported">
</p>

Mooring starts Claude Code, Codex, Hermes Agent, Antigravity CLI (agy), OpenCode and any agent that speaks the Agent Client Protocol (ACP) headless on the Macs you pair with it, and lets you drive them from a browser or a phone: start, chat, answer permission prompts, interrupt, resume and stop. You get a ping when a session needs you, ends or is lost. The server is yours, the Macs dial out to it, and prompts and transcripts never leave the Mac except to the one browser that is watching.

<!-- Screenshot placeholder: the panel's session list and a chat, desktop and phone side by side (1280x640). -->
<!-- Screenshot placeholder: a Telegram "needs input" notice with its answer buttons. -->
<!-- Screenshot placeholder: Mooring for Mac, the menu bar app. -->

## Who it is for

You run long coding agent sessions on one or more Macs (a desk machine, a laptop), and you want to keep them moving from your phone without leaving a terminal open, without a third-party relay, and with every agent in one place. Mooring is single-user by design: one owner, and every linked browser and Telegram chat has full control.

## What it does

- **Sessions on any paired Mac.** Start, resume, fork, stop and archive sessions on any Mac and account, optionally in their own git worktree. New session offers the agents each Mac reports, and for Claude Code and Codex one of the agent's accounts.
- **A chat per session.** Prompt, answer questions and permission requests, interrupt, switch mode and model; see the session's git changes, context gauge and todo list; send images and files from the phone.
- **One conversation, two places.** Continue in panel takes over a `claude` you started in a terminal; Continue on the Mac hands a panel session back to its Mac.
- **Notices where you are.** Telegram, and optionally web push, tell you when a session needs input, ends or is lost; answer from either.
- **Schedules.** Recurring sessions, with catch-up for a Mac that was asleep.
- **Mooring for Mac.** A menu bar app that shows the agent's health, installs and signs in the agent CLIs, and keeps the Mac awake while sessions run.
- **Private by construction.** Prompts, protocol lines and transcript text never reach the server's database, Telegram or a log line; core stores ids, states and allowlisted fields only ([security](docs/security.md)).

## How it fits together

```mermaid
flowchart LR
  owner(["You: browser or phone"])
  tgapi(["Telegram Bot API"])
  pushsvc(["Browser push service"])
  access["Cloudflare Access"]

  subgraph server["Your server (Docker)"]
    panel["panel<br/>web app, browser API, sockets"]
    core["core<br/>HTTP API, scheduler"]
    telegram["telegram<br/>bot, outbox delivery"]
    pg[("Postgres")]
  end

  subgraph mac["Each Mac"]
    app["Mooring.app<br/>menu bar app"]
    agent["agent<br/>mooring CLI, daemon, watchdog"]
    tmux["tmux sessions<br/>claude -p, codex app-server or an agent's acp"]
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
  app -->|"mooring CLI, JSON"| agent
```

Each Mac runs the `mooring` agent as a LaunchAgent. It runs every session headless in tmux behind a small bridge, speaks each agent's own protocol (Claude Code's stream-json, `codex app-server`'s JSON-RPC, ACP for the rest) and holds one outbound websocket to the panel. No Mac accepts a connection. Only core talks to Postgres; the panel, the bot and every agent reach it over HTTP with their own tokens. The full picture is in [docs/architecture.md](docs/architecture.md).

| Path | What it is | README |
|---|---|---|
| `core/` | HTTP API and scheduler, the only Postgres client | [core/README.md](core/README.md) |
| `agent/` | The `mooring` CLI, the launchd agent daemon and the watchdog | [agent/README.md](agent/README.md) |
| `panel/` | FastAPI shim that serves the web app and relays its API and sockets | [panel/README.md](panel/README.md) |
| `panel/web/` | The React web app, installable on a phone | [panel/web/README.md](panel/web/README.md) |
| `telegram/` | The Telegram bot and notification delivery | [telegram/README.md](telegram/README.md) |
| `mac/` | Mooring.app, the WMKit Swift package and the agent launcher | [mac/README.md](mac/README.md) |
| `db/schema.sql` | The Postgres schema; core applies it at start | - |

## Quick start

You need a host with Docker for the server, a domain on Cloudflare (the panel's browser login is Cloudflare Access), and on each Mac [uv](https://docs.astral.sh/uv/), tmux and at least one coding agent CLI.

1. **Deploy the server**: Postgres plus three containers (core, panel, telegram) behind one host name, with `/api` routed to core and the rest to the panel. [docs/deploy.md](docs/deploy.md) walks through it on Coolify; any Docker host with a path-routing proxy works the same way.
2. **Put Cloudflare Access in front of the panel**, with a bypass for the machine routes `/api/*` and `/ws/agent` ([deploy.md, section 5](docs/deploy.md#5-cloudflare-access)).
3. **Pair each Mac.** In the panel, Machines > Add machine shows a one-time code and the commands to copy. On the Mac:

   ```bash
   uv tool install 'git+https://github.com/v-murygin/mooring.git@v0.13.5#subdirectory=agent'
   mooring pair <code> --server https://<your panel host>
   mooring install --watchdog
   ```

4. **Optionally** paste a Telegram bot token in Settings > Telegram, and install Mooring for Mac ([guide](docs/guides/mac-app.md)).

Every step, with the details, is in [docs/guides/install.md](docs/guides/install.md). A one-file `docker compose` quick start and a login without Cloudflare are not there yet; see [Looking for maintainers](#looking-for-maintainers).

## How it compares

A factual snapshot as of December 2026; check each project for its current state.

| | Mooring | [Happy](https://github.com/slopus/happy) | [Paseo](https://github.com/getpaseo/paseo) | [bb](https://github.com/get-bb/bb) | [Claude Code Remote Control](https://code.claude.com/docs/en/remote-control) |
|---|---|---|---|---|---|
| License | MIT | MIT | Apache-2.0 | MIT | proprietary |
| Server | self-hosted, required | hosted relay by default, self-hostable | self-hosted daemon, optional relay | local app and server | Anthropic's |
| Agents | Claude Code, Codex, Hermes, agy, OpenCode, any ACP agent | Claude Code, Codex and more, ACP | Claude Code, Codex, OpenCode and more | your provider CLIs | Claude Code only |
| Clients | web app (installable), Telegram bot, Mac menu bar app | native iOS and Android, web, desktop | desktop, web, mobile, CLI | desktop, web, CLI | claude.ai, Claude apps |
| Login | Cloudflare Access | account, end-to-end encrypted | direct connection or its end-to-end encrypted relay | none on the server API (use a private network) | Claude account |

Pick Happy if you want native mobile apps and end-to-end encryption without running a server. Pick Remote Control if you only use Claude Code and are happy with Anthropic's relay. Pick Mooring if you want one self-hosted place for many agents on several Macs, with Telegram as a second channel.

## FAQ

**Why Cloudflare Access?** It gives a real login (email codes, SSO, passkeys) without Mooring storing a password, and the panel checks the signed assertion itself on every request, so a request that goes around Cloudflare is refused. Machine routes use their own tokens. Support for other identity-aware proxies is a welcome contribution.

**Do my code or my prompts go to the server?** No. The chat travels from the agent through the panel's relay to the one browser that watches, live, and is never stored. Core keeps session states, ids and the fields listed in the [allowlists](docs/security.md#the-hook-allowlist).

**Is it a sandbox?** No. A session runs the agent as you, in the permission mode you choose. Mooring only lets you drive it from elsewhere.

**Linux or Windows machines?** The agent is macOS-only today (launchd, the menu bar app, sleep control). The server runs anywhere Docker runs.

**Several users?** No; Mooring has one owner by design.

## Status

Early. Version 0.13.5, used daily by its author on two Macs until December 2026. The five component versions (agent, core, panel, telegram and the Mac app) move in lockstep, and `tests/test_versions.py` checks that they match. Releases are on [GitHub Releases](https://github.com/v-murygin/mooring/releases).

Known rough edges for a new install: the Mac app's signing and self-update are tied to the original Developer ID, its Pair sheet defaults to the original server, and the state folders still carry an old internal name. Each is a good first project.

## Looking for maintainers

The author has stopped using Mooring day to day, so it needs new hands. If you run coding agents on your Macs and like the idea, you are welcome to adopt it: fix what bites you, review pull requests, or take over a component (the Mac app in Swift, the web app in React, the Python agent and server).

Start with an issue or a [discussion](https://github.com/v-murygin/mooring/discussions), send a first pull request, and commit rights follow for people who keep at it. A small, steady amount of time is worth more than a big burst. The bar is the one in [CONTRIBUTING.md](CONTRIBUTING.md): tests and docs move with the code.

## Documentation

All docs are listed in [docs/README.md](docs/README.md): guides for using Mooring, deploy and release, concepts and reference. To work on the code, start with [docs/development.md](docs/development.md) and [CONTRIBUTING.md](CONTRIBUTING.md). Coding agents read [AGENTS.md](AGENTS.md). Security reports: [SECURITY.md](SECURITY.md).

## License

[MIT](LICENSE). Ported code and fonts keep their own licenses (MIT, Apache-2.0, OFL-1.1): [panel/web/THIRD_PARTY.md](panel/web/THIRD_PARTY.md) and [agent/THIRD_PARTY.md](agent/THIRD_PARTY.md). The panel's look and flows follow [Happy](https://github.com/slopus/happy).
