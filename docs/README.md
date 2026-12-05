# Tether docs

How to use, run, deploy and develop Tether, which runs and watches Claude Code sessions on your Macs from a web panel and a Telegram bot.

## Guides

- [Install the agent](guides/install.md): install, pair and update the agent on a Mac, the watchdog, cswap's first use, and removing a machine.
- [The panel](guides/panel.md): sessions, chat and history, attachments, changes, worktrees, archive, schedules and web push on a phone.
- [The Telegram bot](guides/telegram.md): what the bot shows and how to act on sessions from Telegram.
- [Tether for Mac](guides/mac-app.md): the menu bar app, its settings, keep awake, remote access with the lid closed, the built-in agent, tools, accounts and its own updates.
- [Troubleshooting](guides/troubleshooting.md): symptoms, the check for each and the fix, including an offline machine.

## Operating

- [Deploy](deploy.md): the first install of the server side on Coolify, GitHub and Cloudflare.
- [Release](release.md): the version bump, tag, deploy order, agent update and the Mac app build.

## Concepts

- [Architecture](architecture.md): the containers, the codemap, how a session's data flows, invariants and the glossary.
- [Sessions](sessions.md): how a session starts, lives and ends, and how its notifications read.
- [Security](security.md): the Cloudflare Access split, the tokens and their scopes, and what is never stored or logged.

## Reference

- [CLI](reference/cli.md): every `tether` command and its options.
- [Configuration](reference/configuration.md): every environment variable, the agent's `config.toml` and the files on a Mac.
- [Protocol](reference/protocol.md): the agent's socket and HTTP contract with core, and the JSON contract between the CLI and the Mac app.
- [Claude Code behaviour](reference/claude-code.md): the hook, transcript and flag behaviour of Claude Code that Tether relies on.
- [Dialog keys](reference/dialog-keys.md): the keys that answer each Claude Code dialog.

## Development

- [Development](development.md): prerequisites, a local run, the test database, the web app against a backend, and issues and labels.

## Specs in progress

- [Agent engine: the agent contract](specs/agent-engine.md): how Tether drives Claude Code, Codex and ACP agents through one contract: the bridge, commands, events, answers, capabilities, modes, data and tests.
- [Agent engine: findings](specs/agent-engine-findings.md): what Claude Code, Codex and ACP agents send and accept headless, the base for the agent contract.
