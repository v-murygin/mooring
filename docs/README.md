# Mooring docs

How to use, run, deploy and develop Mooring, which runs and watches coding agent sessions (Claude Code, Codex, Hermes, agy, OpenCode and your own ACP agents) on your Macs from a web panel and a Telegram bot.

## Guides

- [Install the agent](guides/install.md): install, pair and update the agent on a Mac, the watchdog, cswap's first use, and removing a machine.
- [The panel](guides/panel.md): sessions, chat and history, attachments, changes, worktrees, archive, schedules and web push on a phone.
- [The Telegram bot](guides/telegram.md): what the bot shows and how to act on sessions from Telegram.
- [Mooring for Mac](guides/mac-app.md): the menu bar app, its settings, keep awake, remote access with the lid closed, the built-in agent, the coding agents and their accounts, tools and its own updates.
- [Troubleshooting](guides/troubleshooting.md): symptoms, the check for each and the fix, including an offline machine.

## Operating

- [Deploy](deploy.md): the first install of the server side on Coolify, GitHub and Cloudflare.
- [Release](release.md): the version bump, tag, deploy order, agent update and the Mac app build.

## Concepts

- [Architecture](architecture.md): the containers, the codemap, how a session's data flows, invariants and the glossary.
- [Sessions](sessions.md): how a session starts, lives and ends, and how its notifications read.
- [Security](security.md): the Cloudflare Access split, the tokens and their scopes, and what is never stored or logged.

## Reference

- [CLI](reference/cli.md): every `mooring` command and its options.
- [Configuration](reference/configuration.md): every environment variable, the agent's `config.toml` and the files on a Mac.
- [Protocol](reference/protocol.md): the agent's socket and HTTP contract with core, and the JSON contract between the CLI and the Mac app.
- [Chat items](reference/chat-items.md): the neutral item format the panel's chat renders: updates, fields per kind, facts, limits and ids.
- [Claude Code behaviour](reference/claude-code.md): the hook, transcript and flag behaviour of Claude Code that Mooring relies on.
- [Agents](reference/agent-clis.md): what Codex and the ACP agents send and accept headless, the versions it was recorded at, and how to record a new one.

## Development

- [Development](development.md): prerequisites, a local run, the test database, the web app against a backend, and issues and labels.

## Project

- [Contributing](../CONTRIBUTING.md): how to propose a change, run the checks and open a pull request.
- [Code of Conduct](../CODE_OF_CONDUCT.md): the Contributor Covenant 3.0, and how to report a violation.
- [Security policy](../SECURITY.md): how to report a vulnerability privately, and what is in scope.
- [License](../LICENSE): MIT; ported code keeps its own license, listed in [panel/web/THIRD_PARTY.md](../panel/web/THIRD_PARTY.md) and [agent/THIRD_PARTY.md](../agent/THIRD_PARTY.md).
