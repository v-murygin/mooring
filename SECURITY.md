# Security policy

Mooring runs coding agents on your Macs with your permissions, so a flaw in it can hand a stranger a shell. Please report one privately.

## Report a vulnerability

Use GitHub's private vulnerability reporting: [open a draft security advisory](https://github.com/v-murygin/mooring/security/advisories/new) (the Security tab > Report a vulnerability). Only the maintainers see it.

Please do not open a public issue, discussion or pull request for a vulnerability, and do not put a working exploit against someone else's server anywhere public.

A useful report says:

- the component (core, panel, the web app, telegram, the agent, Mooring.app) and the version or commit;
- what an attacker needs first (nothing, a machine token, a Cloudflare Access session, a local account on the Mac) and what they get;
- the steps to reproduce, on your own install.

Never include a real token, prompt or transcript; a redacted sample is enough.

## What to expect

Mooring is maintained by volunteers in their spare time. A maintainer acknowledges a report within 7 days when possible, agrees a fix and a disclosure date with you in the advisory, and credits you in the advisory unless you ask otherwise. If you hear nothing in 14 days, comment on the advisory again.

## Supported versions

Only the latest release gets security fixes. The server apps, the agent and the Mac app move in lockstep, so a fix ships as a new version of all of them.

## Scope

In scope, for example:

- reaching a browser path of the panel without a valid Cloudflare Access assertion, or a cross-site request it accepts;
- a machine token acting on another machine's rows, or a front token reaching a route outside its scopes;
- owner text (a prompt, an answer, a file name) reaching a shell, an argv item or a tmux argument;
- a prompt, protocol line, transcript text or secret reaching core, Postgres, Telegram or a log line;
- the Mac app's self-update installing something not signed by the expected team, or the remote access sudoers rule allowing more than `pmset -a disablesleep`.

Out of scope: what a coding agent does in the permission mode you started it in (Mooring is not a sandbox, see [docs/security.md](docs/security.md)), attacks that need the owner's own unlocked Mac account, and the security of Cloudflare, Telegram, GitHub or the agent CLIs themselves; report those to their vendors.

How Mooring is meant to be secured is in [docs/security.md](docs/security.md).
