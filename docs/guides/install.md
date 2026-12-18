# Install the agent on a Mac

The agent is the `mooring` program that runs on each Mac. It runs the Mac's platform sessions headless in tmux, watches the Claude Code sessions you start by hand, and talks to the server. This page installs it, pairs it, updates it and removes it, and lists where its files live. The server side (apps, domain, environment variables) is in [deploy.md](../deploy.md). The menu bar app is in [mac-app.md](mac-app.md). When something fails, see [troubleshooting.md](troubleshooting.md).

Prerequisites: macOS, [uv](https://docs.astral.sh/uv/), tmux and Claude Code. git is optional: without it sessions run, but the panel shows no changed files or diffs, `@` offers no files and a session cannot start in its own worktree. The Mac app's Settings > Tools and Settings > Agents (or `mooring tools`) check and install them, and also Codex, Hermes Agent, Antigravity CLI and OpenCode, which are optional: `mooring tools run <agent> install` or Install on the agent's page in Settings > Agents runs the vendor's own installer line, shown in full first. `mooring doctor` (Settings > Diagnostics) then checks each installed agent for its version and its sign-in.

## Install

1. In the panel, Machines > Add machine: name the Mac and create a pairing code (valid 10 minutes, shown once). The dialog shows three lines to copy: the install command, the pair command and the watchdog command.
2. Install the agent. On Apple silicon, Mooring.app carries it: install the app ([mac-app.md](mac-app.md)) and its setup installs the built-in agent, which links `~/.local/bin/mooring` and `wm` into the app, so the app and the agent are one install and update together. Without the app, or on an Intel Mac, install it with uv. The dialog's install command is this line with the panel's `WM_AGENT_INSTALL` (a pinned release tag of this repo) filled in:

   ```bash
   uv tool install '<WM_AGENT_INSTALL>'
   ```

   The agent installs from this repository's source, pinned to a release tag. `WM_AGENT_INSTALL` has this shape:

   ```text
   git+https://github.com/v-murygin/mooring.git@<tag>#subdirectory=agent
   ```

   For example:

   ```bash
   uv tool install 'git+https://github.com/v-murygin/mooring.git@v0.13.5#subdirectory=agent'
   ```

   For a private fork use the `git+ssh://git@github.com/<owner>/<repo>.git@<tag>#subdirectory=agent` form; the Mac then needs an SSH key GitHub accepts for that repository.

   Keep the quotes: zsh would read the `#subdirectory=agent` part as a glob.

3. Pair, once per machine. The code is single-use:

   ```bash
   mooring pair <code> --server https://<your panel host>
   ```

   The credentials land in `~/.config/workflow-murygin/credentials.json`.
4. Install the hooks and the LaunchAgents:

   ```bash
   mooring install [--watchdog]
   ```

   `mooring install` needs `mooring` on PATH and a paired machine. Run from the agent built into Mooring.app, it first links `~/.local/bin/mooring` and `wm` to it. It writes:
   - the fast-path hook script `~/.local/state/workflow-murygin/bin/wm-hook-fast`;
   - the hook entries in `~/.claude/settings.json` (thirteen: `SessionStart`, `UserPromptSubmit`, `PermissionRequest`, `PermissionDenied`, `PostToolUse`, `PostToolUseFailure`, `Elicitation`, `ElicitationResult`, `Notification`, `Stop`, `StopFailure`, `SessionEnd`, and `PreToolUse` for `AskUserQuestion`), merged without touching any hook of yours;
   - three guard rules added to `permissions.deny` in the same file, so sessions cannot read or overwrite the agent's key file or write its spool ([why](../security.md#sessions-and-the-key-file)); every rule of yours and every other key stays as it was; before each write it saves the existing file as `settings.json.wm-backup-<UTC time>` next to it, never over an earlier backup;
   - the agent LaunchAgent `com.murygin.workflow-murygin.agent` in `~/Library/LaunchAgents/`, loaded in the `gui/<uid>` domain;
   - with `--watchdog`, a second LaunchAgent `com.murygin.workflow-murygin.watchdog`, and a note to core that this machine has a watchdog (the panel then shows the Watchdog section for it).

   Re-running `mooring install` is safe: our hook entries are replaced in place, and a job you stopped from the panel stays stopped.

To take a machine out again, see [Remove a machine](#remove-a-machine).

## cswap, first use at the console

If the Mac uses cswap for several accounts, check once that the agent can read them: Check cswap Access on Claude Code's page in the Mac app's Settings > Agents, or `mooring tools prepare cswap` in a Terminal at the Mac. The app shows how many accounts this login session reads and when the agent last read them; the command prints the count and the active account. Over SSH the check refuses ("Run this from the Mac's own screen").

Only when the check fails, or `mooring doctor` reports "The agent reads cswap" as failing, do this once while sitting at the Mac. A Keychain access prompt appears only on the console, never over SSH or from a background job, so a call from the launchd context would block unanswered.

```bash
cswap list --json
cswap switch <number>
```

Run `cswap list --json` from a Terminal started from the login session, answer the prompt with Always Allow, then run one `cswap switch` by hand to the account that is already active (or back and forth once). After that the agent's own calls (each limited to 30 s) pass without a prompt; run the check again.

A Claude session runs on the Mac's active account by default and follows it: a `cswap switch` (by hand, from the Mac app, the panel or Telegram) moves every such session to the new account, also one that is running. A session pinned to an account, when you start or resume it in the panel or Telegram, runs `cswap run <number> --share-history -- claude -p ...` in its own pane instead: it stays on that account whatever the Mac switches to, and its transcripts stay in `~/.claude/projects` like any other.

## Codex

To run Codex sessions, install the Codex CLI on the Mac so `codex` is on the agent's PATH, then sign it in once: `codex login` in the machine shell (or a Terminal at the Mac). Mooring finds it within a minute while no Codex entry is listed, or at once after an agent restart (once listed, the version is checked hourly); its models then appear in the panel's agent picker, and whether it is signed in follows the account read every 5 minutes. Mooring never reads Codex's sign-in file: it asks `codex app-server` for the account and its limits every 5 minutes.

Each Codex account is a `CODEX_HOME` folder listed in `codex_homes` in `config.toml` ([configuration](../reference/configuration.md)); the default is `~/.codex` alone. For a second account, create the folder (Codex refuses a `CODEX_HOME` that does not exist, so `mkdir ~/.codex-work` first), sign it in with `CODEX_HOME=~/.codex-work codex login`, add it with `codex_homes = ["~/.codex", "~/.codex-work"]` (or `mooring config set codex_homes '["~/.codex", "~/.codex-work"]'`, or Add Account... on Codex's page in the Mac app's Settings > Agents), and restart the agent. `mooring accounts signin codex 2` (or Sign In... in the app) runs `codex login` for the second folder. A session started without an account runs in the first folder; one started on account 2 runs in the second.

## Hermes, agy and OpenCode

Mooring runs these agents over the Agent Client Protocol (ACP): it starts `hermes acp`, `agy acp` or `opencode acp` and speaks JSON-RPC with it over stdio. Install each on the Mac so its command is on the agent's PATH, then sign it in once in the machine shell (or a Terminal at the Mac):

| Agent | Install | Sign in | Version |
|---|---|---|---|
| Hermes | Hermes Agent | `hermes model` | 0.23.4 or later |
| agy | Antigravity CLI | `agy` once, or `agy acp --login` | 1.5.0 or later, the first with `agy acp` |
| OpenCode | OpenCode | `opencode auth login` | any with `opencode acp` |

Each agent keeps its own provider login in its own config; Mooring never reads it, and every ACP agent it starts runs without `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `CODEX_API_KEY` and `CODEX_HOME`. Mooring finds an agent at the next hourly check, or at once after an agent restart: a probe starts `<agent> acp`, opens one empty session in `~/.local/state/workflow-murygin/probe/<agent>/` and reads its models, effort levels and modes, then ends it within 20 s. It sends no prompt, so no tokens are spent; an agent that lists its sessions may show that empty one. An agent that answers it must sign in first is reported signed out, and is probed again every 5 minutes, so a sign-in shows without an agent restart; one older than the version above is reported signed out with no models, and needs an update.

Each agent runs in the Mooring modes its own settings can match:

| Agent | Modes | Asks before a shell command |
|---|---|---|
| Hermes | `ask`, `auto_edit`, `full` | never, in any mode |
| agy | `ask` (agy's `default`), `auto_edit` (`accept-edits`), `plan` (`plan`), `auto` (`auto`: approves edits and safe commands, asks before irreversible ones) | yes, in `ask`; agy has no mode that never asks, so no `full` |
| OpenCode | `ask`, `auto_edit`, `plan`, `full` | in `ask`, `auto_edit` and `plan` |

A mode change in a running Hermes or agy session takes effect at once. OpenCode asks only through its permission config, which it reads when it starts: Mooring starts it with a file of its own for the session's mode, `~/.local/state/workflow-murygin/opencode/permission-<mode>.json`, named in `OPENCODE_CONFIG` (`ask` and `plan` ask before an edit and a shell command, `auto_edit` before a shell command only, `full` before neither). OpenCode merges that file over its own config, so your models and providers stay as they are. A running OpenCode session keeps its mode: the mode chip says so, and a new session takes another mode.

## Update

Machines > the machine's Watchdog section > Tag, then Update. The tag is a release tag in the form `vX.Y.Z` (anything else is refused). The watchdog runs `uv tool install` from the same source the agent was installed from, restarts the agent, reports the result and re-executes itself as the new code. Update needs the watchdog: a machine installed without `--watchdog` is updated by running `uv tool install` again by hand and then `mooring install`. The agent built into Mooring.app is updated with the app instead: the watchdog's Update and `mooring ctl update` refuse it with "This agent ships inside Mooring.app: update the app instead". At the Mac, `mooring ctl update <tag>` also updates a uv-installed agent (no watchdog or server needed: it installs the tag from the same source and restarts the agent, and the watchdog when it runs); the Mac app offers this as Update Agent when the agent is older than the app.

## The watchdog

The Watchdog section of a machine shows its last beat, version and last command, and has:

- **Start** - enables the agent job and starts it, and removes `agent.crashloop` if the fuse had stopped it.
- **Stop** - disables the job and boots it out; the agent stays stopped until Start (also across `mooring install`).
- **Restart** - removes `agent.crashloop` if the fuse had stopped the agent, then `launchctl kickstart -k` of the agent. Refused when the job is not loaded (use Start).
- **Update** - see above.

Independently of the panel, the watchdog restarts an agent whose alive file has gone stale or whose heartbeat core reports as too old, within a restart budget; when the budget is spent it gives up and says so.

## Remove a machine

Machines > Remove > Remove machine. Core drops the machine's token and the panel closes the Mac's live connection at once; its sessions stay in the list. On the Mac, unload the jobs and delete their plists:

```bash
launchctl bootout gui/$(id -u)/com.murygin.workflow-murygin.agent
launchctl bootout gui/$(id -u)/com.murygin.workflow-murygin.watchdog
rm ~/Library/LaunchAgents/com.murygin.workflow-murygin.agent.plist
rm ~/Library/LaunchAgents/com.murygin.workflow-murygin.watchdog.plist
```

The hook entries in `~/.claude/settings.json` do nothing without a paired agent, and the backups `settings.json.wm-backup-*` stay. `uv tool uninstall mooring` removes the program; a built-in agent goes with Mooring.app, and the links `~/.local/bin/mooring` and `wm` can then be removed.

## Where things live

| Path | What |
|---|---|
| `~/.config/workflow-murygin/` | the config directory: `credentials.json` (the machine token), `config.toml` |
| `~/.local/state/workflow-murygin/` | the state directory |
| `~/.local/state/workflow-murygin/agent.alive` | touched by the agent only while every one of its loops makes progress |
| `~/.local/state/workflow-murygin/spool/` | hook records, agent events and report files waiting for the forwarder |
| `~/.local/state/workflow-murygin/b/` | each platform session's bridge socket (folder 0700) |
| `~/.local/state/workflow-murygin/offsets.json` | the forwarder's read offsets |
| `~/.local/state/workflow-murygin/agent.log` | the agent log (rotating); never holds prompts, an agent's protocol lines or transcript text |
| `~/.local/state/workflow-murygin/attachments/cs-<id>/` | files sent from the panel to one session (see [panel.md](panel.md#attachments)) |
| `~/.local/state/workflow-murygin/agent.crashloop` | present when the crash-loop fuse stopped the agent |
| `~/.local/state/workflow-murygin/status.json` | the agent's own state, rewritten every few seconds; read by `mooring status` and the Mac app |
| `~/.local/state/workflow-murygin/watchdog.json` | the watchdog's last pass and action; read the same way |
| `~/.local/state/workflow-murygin/bin/wm-hook-fast` | the fast-path hook script |
| `~/.local/state/workflow-murygin/lid.held` | present while the agent holds `SleepDisabled` for remote access |
| `~/.local/bin/mooring`, `wm` | links into `Mooring.app/Contents/Resources/agent/bin/mooring` for the built-in agent |
| `/etc/sudoers.d/mooring` | the remote access rule the app writes once |
| `~/Library/Logs/workflow-murygin-agent.out.log` and `workflow-murygin-agent.err.log` | standard output and error of the agent LaunchAgent |
| `~/Library/Logs/workflow-murygin-watchdog.out.log` and `workflow-murygin-watchdog.err.log` | the same for the watchdog LaunchAgent |
| `~/Library/LaunchAgents/com.murygin.workflow-murygin.agent.plist` and `...watchdog.plist` | the two LaunchAgents, labels `com.murygin.workflow-murygin.agent` and `com.murygin.workflow-murygin.watchdog` |

The tmux server of the platform sessions runs on its own socket `wm`. Each pane runs the session's bridge, which owns the agent CLI (`claude -p`, `codex app-server` or `<agent> acp`); there is nothing to type into. When the CLI exits the pane stays until core has the end: a session you stopped is closed then, one that exited or crashed 10 minutes later, with the CLI's error output still on it.
