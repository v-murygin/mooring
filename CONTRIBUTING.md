# Contributing to Mooring

Thanks for looking. Mooring is a small project run by volunteers, and help of any size is welcome: a bug report with clear steps, a docs fix, a test, or a feature that was agreed in an issue first.

## Before you start

- **Questions and ideas** go to [GitHub Discussions](https://github.com/v-murygin/mooring/discussions). **Bugs and agreed features** go to [Issues](https://github.com/v-murygin/mooring/issues), using the forms there.
- **Open an issue before a large change** (a new component, a new auth method, a change to the protocol or `db/schema.sql`), so the design is agreed before you spend time on code. Schema changes are additive only; see the invariants in [docs/architecture.md](docs/architecture.md#invariants).
- **Security problems** go through private reporting, never a public issue: [SECURITY.md](SECURITY.md).

## Set up and run the tests

[docs/development.md](docs/development.md) covers the prerequisites, the throwaway test database, a local run of the server side and the web app against a backend. Each component's README has its exact test, lint and type check commands:

- [core/README.md](core/README.md), [panel/README.md](panel/README.md), [panel/web/README.md](panel/web/README.md), [telegram/README.md](telegram/README.md), [agent/README.md](agent/README.md), [mac/README.md](mac/README.md)

Tests never touch your real machine: tmux runs on a private socket, and `claude`, `cswap`, `launchctl` and the other system tools are fakes. A test that needs Postgres fails, not skips, when the test database is down.

## The rules

[AGENTS.md](AGENTS.md) is the one list of repository rules, for people and coding agents alike. The ones that surprise newcomers most:

- Only core talks to Postgres.
- No secret, prompt, protocol line or transcript text in code, fixtures, logs or Postgres rows.
- A change to behaviour, a command, config or an API updates its doc in the same commit. Docs describe the product as it is, in present tense.
- Short dash `-` only, never an en or em dash. No Prettier.
- No AI attribution lines in commit messages. Using a coding agent to write the change is fine; you are the author and you answer for it.

## A pull request is ready when

1. The targeted tests of what you changed pass, with the commands in the component README.
2. The repo-wide checks pass: `uv run --with pytest pytest tests/ -q` (boundary, names, versions, docs).
3. The lint and type check of each component you touched pass.
4. The docs that describe what you changed are updated.

Open it against `develop`. Fill in the pull request template; say what you ran and what you could not run (for example the Mac app build without a Developer ID).

## Code of conduct

Everyone in this project's spaces follows the [Code of Conduct](CODE_OF_CONDUCT.md).

## License

By contributing you agree that your contribution is licensed under the project's [MIT License](LICENSE).
