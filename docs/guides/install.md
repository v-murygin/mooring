# Install the agent on a Mac

The agent is the `tether` program that runs on each Mac. It keeps the Mac's Claude Code sessions in tmux and talks to the server. This page installs it, pairs it, updates it and removes it, and lists where its files live. The server side (apps, domain, environment variables) is in [deploy.md](../deploy.md). The menu bar app is in [mac-app.md](mac-app.md). When something fails, see [troubleshooting.md](troubleshooting.md).

Prerequisites: macOS, [uv](https://docs.astral.sh/uv/), tmux, git and Claude Code. The Mac app's Settings > Tools (or `tether tools`) checks and installs them.

## Install

1. In the panel, Machines > Add machine: name the Mac and create a pairing code (valid 10 minutes, shown once). The dialog shows three lines to copy: the install command, the pair command and the watchdog command.
2. Install the agent. On Apple silicon, Tether.app carries it: install the app ([mac-app.md](mac-app.md)) and its setup installs the built-in agent, which links `~/.local/bin/tether` and `wm` into the app, so the app and the agent are one install and update together. Without the app, or on an Intel Mac, install it with uv. The dialog's install command is this line with the panel's `WM_AGENT_INSTALL` (a pinned release tag of this repo) filled in:

   ```bash
   uv tool install '<WM_AGENT_INSTALL>'
   ```

   The agent's source is the private repository `v-murygin/tether`, so the install line is the git+ssh form pinned to a release tag, and the Mac needs an SSH key that GitHub accepts for that repository. `WM_AGENT_INSTALL` has this shape:

   ```text
   git+ssh://git@github.com/v-murygin/tether.git@<tag>#subdirectory=agent
   ```

   For example:

   ```bash
   uv tool install 'git+ssh://git@github.com/v-murygin/tether.git@v0.6.0#subdirectory=agent'
   ```

   Keep the quotes: zsh would read the `#subdirectory=agent` part as a glob.

3. Pair, once per machine. The code is single-use:

   ```bash
   tether pair <code> --server https://agents.murygin.app
   ```

   The credentials land in `~/.config/workflow-murygin/credentials.json`.
4. Install the hooks and the LaunchAgents:

   ```bash
   tether install [--watchdog] [--alias]
   ```

   `tether install` needs `tether` on PATH and a paired machine. Run from the agent built into Tether.app, it first links `~/.local/bin/tether` and `wm` to it. It writes:
   - the fast-path hook script `~/.local/state/workflow-murygin/bin/wm-hook-fast`;
   - the hook entries in `~/.claude/settings.json` (thirteen: `SessionStart`, `UserPromptSubmit`, `PermissionRequest`, `PermissionDenied`, `PostToolUse`, `PostToolUseFailure`, `Elicitation`, `ElicitationResult`, `Notification`, `Stop`, `StopFailure`, `SessionEnd`, and `PreToolUse` for `AskUserQuestion`), merged without touching any hook of yours;
   - three guard rules added to `permissions.deny` in the same file, so sessions cannot read or overwrite the agent's key file or write its spool ([why](../security.md#sessions-and-the-key-file)); every rule of yours and every other key stays as it was; before each write it saves the existing file as `settings.json.wm-backup-<UTC time>` next to it, never over an earlier backup;
   - the agent LaunchAgent `com.murygin.workflow-murygin.agent` in `~/Library/LaunchAgents/`, loaded in the `gui/<uid>` domain;
   - with `--watchdog`, a second LaunchAgent `com.murygin.workflow-murygin.watchdog`, and a note to core that this machine has a watchdog (the panel then shows the Watchdog section for it);
   - with `--alias`, the line `alias claude='tether run'` in `~/.zshrc`.

   Re-running `tether install` is safe: our hook entries are replaced in place, and a job you stopped from the panel stays stopped.

To take a machine out again, see [Remove a machine](#remove-a-machine).

## cswap, first use at the console

If the Mac uses cswap for several accounts, check once that the agent can read them: Settings > Accounts > Check cswap Access in the Mac app, or `tether tools prepare cswap` in a Terminal at the Mac. The app shows how many accounts this login session reads and when the agent last read them; the command prints the count and the active account. Over SSH the check refuses ("Run this from the Mac's own screen").

Only when the check fails, or `tether doctor` reports "The agent reads cswap" as failing, do this once while sitting at the Mac. A Keychain access prompt appears only on the console, never over SSH or from a background job, so a call from the launchd context would block unanswered.

```bash
cswap list --json
cswap switch <number>
```

Run `cswap list --json` from a Terminal started from the login session, answer the prompt with Always Allow, then run one `cswap switch` by hand to the account that is already active (or back and forth once). After that the agent's own calls (each limited to 30 s) pass without a prompt; run the check again. A cswap switch changes the account of every claude on the Mac.

## Update

Machines > the machine's Watchdog section > Tag, then Update. The tag is a release tag in the form `vX.Y.Z` (anything else is refused). The watchdog runs `uv tool install` from the same source the agent was installed from, restarts the agent, reports the result and re-executes itself as the new code. Update needs the watchdog: a machine installed without `--watchdog` is updated by running `uv tool install` again by hand and then `tether install`. The agent built into Tether.app is updated with the app instead: the watchdog's Update and `tether ctl update` refuse it with "This agent ships inside Tether.app: update the app instead". At the Mac, `tether ctl update <tag>` also updates a uv-installed agent (no watchdog or server needed: it installs the tag from the same source and restarts the agent, and the watchdog when it runs); the Mac app offers this as Update Agent when the agent is older than the app.

## The watchdog

The Watchdog section of a machine shows its last beat, version and last command, and has:

- **Start** - enables the agent job and starts it, and removes `agent.crashloop` if the fuse had stopped it.
- **Stop** - disables the job and boots it out; the agent stays stopped until Start (also across `tether install`).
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

The hook entries in `~/.claude/settings.json` do nothing without a paired agent, and the backups `settings.json.wm-backup-*` stay. `uv tool uninstall tether` removes the program; a built-in agent goes with Tether.app, and the links `~/.local/bin/tether` and `wm` can then be removed.

## Where things live

| Path | What |
|---|---|
| `~/.config/workflow-murygin/` | the config directory: `credentials.json` (the machine token), `config.toml` |
| `~/.local/state/workflow-murygin/` | the state directory |
| `~/.local/state/workflow-murygin/agent.alive` | touched by the agent only while every one of its loops makes progress |
| `~/.local/state/workflow-murygin/spool/` | hook records and report files waiting for the forwarder |
| `~/.local/state/workflow-murygin/offsets.json` | the forwarder's read offsets |
| `~/.local/state/workflow-murygin/agent.log` | the agent log (rotating); never holds prompts, pane bytes or transcript text |
| `~/.local/state/workflow-murygin/attachments/cs-<id>/` | files sent from the panel to one session (see [panel.md](panel.md#attachments)) |
| `~/.local/state/workflow-murygin/agent.crashloop` | present when the crash-loop fuse stopped the agent |
| `~/.local/state/workflow-murygin/status.json` | the agent's own state, rewritten every few seconds; read by `tether status` and the Mac app |
| `~/.local/state/workflow-murygin/watchdog.json` | the watchdog's last pass and action; read the same way |
| `~/.local/state/workflow-murygin/bin/wm-hook-fast` | the fast-path hook script |
| `~/.local/state/workflow-murygin/lid.held` | present while the agent holds `SleepDisabled` for remote access |
| `~/.local/bin/tether`, `wm` | links into `Tether.app/Contents/Resources/agent/bin/tether` for the built-in agent |
| `/etc/sudoers.d/tether` | the remote access rule the app writes once |
| `~/Library/Logs/workflow-murygin-agent.out.log` and `workflow-murygin-agent.err.log` | standard output and error of the agent LaunchAgent |
| `~/Library/Logs/workflow-murygin-watchdog.out.log` and `workflow-murygin-watchdog.err.log` | the same for the watchdog LaunchAgent |
| `~/Library/LaunchAgents/com.murygin.workflow-murygin.agent.plist` and `...watchdog.plist` | the two LaunchAgents, labels `com.murygin.workflow-murygin.agent` and `com.murygin.workflow-murygin.watchdog` |

The tmux server of the platform sessions runs on its own socket `wm`. When claude exits the pane stays until core has the end: a session you stopped is closed then, one that exited or crashed 10 minutes later, so its last screen can still be read with `tmux -L wm attach -t cs-<id>`.
