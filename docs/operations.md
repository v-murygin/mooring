# Operations

How to run the agent on a Mac and what to do when it misbehaves. The apps, domain and environment variables of the server side are in [deploy.md](deploy.md); this page does not repeat them.

## Install on a Mac

1. In the panel, Machines > Add machine: name the Mac and create a pairing code (valid 10 minutes, shown once). The dialog shows three lines to copy: the install command, the pair command and the watchdog command.
2. Install the agent with uv. The dialog's install command is this line with the panel's `WM_AGENT_INSTALL` (a pinned release tag of this repo) filled in:

   ```bash
   uv tool install '<WM_AGENT_INSTALL>'
   ```

   Keep the quotes: zsh would read the `#subdirectory=agent` part as a glob.

3. Pair, once per machine. The code is single-use:

   ```bash
   wm pair <code> --server https://agents.murygin.app
   ```

   The credentials land in `~/.config/workflow-murygin/credentials.json`.
4. Install the hooks and the LaunchAgents:

   ```bash
   wm install [--watchdog] [--alias]
   ```

   `wm install` needs `wm` on PATH and a paired machine. It writes:
   - the fast-path hook script `~/.local/state/workflow-murygin/bin/wm-hook-fast`;
   - the hook entries in `~/.claude/settings.json` (thirteen: `SessionStart`, `UserPromptSubmit`, `PermissionRequest`, `PermissionDenied`, `PostToolUse`, `PostToolUseFailure`, `Elicitation`, `ElicitationResult`, `Notification`, `Stop`, `StopFailure`, `SessionEnd`, and `PreToolUse` for `AskUserQuestion`), merged without touching any hook of yours or any key outside `hooks`; before the first write it saves the old file as `settings.json.wm-backup-<UTC time>` next to it;
   - the agent LaunchAgent `com.murygin.workflow-murygin.agent` in `~/Library/LaunchAgents/`, loaded in the `gui/<uid>` domain;
   - with `--watchdog`, a second LaunchAgent `com.murygin.workflow-murygin.watchdog`, and a note to core that this machine has a watchdog (the panel then shows the Watchdog section for it);
   - with `--alias`, the line `alias claude='wm run'` in `~/.zshrc`.

   Re-running `wm install` is safe: our hook entries are replaced in place, and a job you stopped from the panel stays stopped.

## cswap, first use at the console

If the Mac uses cswap for several accounts, do this once while sitting at the Mac, before relying on the panel's account switch. The Keychain access prompt appears only on the console, never over SSH or from a background job, so the first call from the launchd context would block unanswered.

```bash
cswap list --json
cswap switch <number>
```

Run `cswap list --json` from a Terminal started from the login session, answer the prompt with Always Allow, then run one `cswap switch` by hand to the account that is already active (or back and forth once). After that the agent's own calls (each limited to 30 s) pass without a prompt. A cswap switch changes the account of every claude on the Mac.

## Update

Machines > the machine's Watchdog section > Tag, then Update. The tag is a release tag in the form `vX.Y.Z` (anything else is refused). The watchdog runs `uv tool install` from the same source the agent was installed from, restarts the agent, reports the result and re-executes itself as the new code. Update needs the watchdog: a machine installed without `--watchdog` is updated by running `uv tool install` again by hand and then `wm install`.

## The watchdog

The Watchdog section of a machine shows its last beat, version and last command, and has:

- **Start** - enables the agent job and starts it, and removes `agent.crashloop` if the fuse had stopped it.
- **Stop** - disables the job and boots it out; the agent stays stopped until Start (also across `wm install`).
- **Restart** - `launchctl kickstart -k` of the agent. Refused while `agent.crashloop` exists (use Start) or when the job is not loaded.
- **Update** - see above.

Independently of the panel, the watchdog restarts an agent whose alive file has gone stale or whose heartbeat core reports as too old, within a restart budget; when the budget is spent it gives up and says so.

## Remove machine

Machines > Remove > Remove machine. Core drops the machine's token; its sessions stay in the list. On the Mac, run `launchctl bootout gui/$(id -u)/com.murygin.workflow-murygin.agent` (and the same for `.watchdog`) and delete the plists in `~/Library/LaunchAgents/` to stop the jobs; the hook entries in `~/.claude/settings.json` do nothing without a paired agent, and the backups `settings.json.wm-backup-*` stay.

## Where things live

| Path | What |
|---|---|
| `~/.config/workflow-murygin/` | `credentials.json` (the machine token), `config.toml` |
| `~/.local/state/workflow-murygin/agent.alive` | touched by the agent only while every one of its loops makes progress |
| `~/.local/state/workflow-murygin/spool/` | hook records and report files waiting for the forwarder |
| `~/.local/state/workflow-murygin/offsets.json` | the forwarder's read offsets |
| `~/.local/state/workflow-murygin/agent.log` | the agent log (rotating); never holds prompts, pane bytes or transcript text |
| `~/.local/state/workflow-murygin/agent.crashloop` | present when the crash-loop fuse stopped the agent |
| `~/.local/state/workflow-murygin/bin/wm-hook-fast` | the fast-path hook script |
| `~/Library/LaunchAgents/com.murygin.workflow-murygin.*.plist` | the two LaunchAgents |

The tmux server of the platform sessions runs on its own socket `wm`.

## Inside a session

- Attach to a platform session in a terminal: `tmux -L wm attach -t cs-<id>` (the id is the session id the panel shows). Detach with the tmux prefix and `d`; do not exit the pane.
- `wm run [claude arguments]` - start claude through the agent so it is tracked as a platform session of this Mac and attached in your terminal. When the agent is not running or the Mac is not paired it starts the real `claude` directly and says so. With `--alias` the plain `claude` command does this. Every argument goes to claude, except a first `-h` or `--help`: that prints `wm run`'s own usage and starts nothing (so with the alias, `claude --help` does too; `command claude --help` is claude's own help).
- `wm ask <text>` - from inside a session, ask the owner a question: it arrives as a needs-input message (up to 4000 characters).
- `wm report --status done|failed --summary-file <file> [--attach <json file>...]` - from inside a session, file the session's one report (summary and JSON attachments; each file up to 64 KB, the whole report under 800 KB).
- `wm meta key=value...` - from inside a session, attach short labels to it (keys `[a-z][a-z0-9_]{0,31}`, values up to 200 characters).

`wm ask`, `wm report` and `wm meta` find their session by walking up to the nearest claude process and fail with a message when run outside one. Each one, and `wm` itself, prints its usage for `-h` or `--help` and does nothing else.

## Chat and History

A session's page has a Chat tab and, for live sessions started through the platform or `wm run`, a Terminal tab and the controls; an ended session shows Chat only. On a phone the Chat tab opens first; the last tab chosen is remembered in the browser. A session started outside the platform (plain `claude` without `wm run`) is read-only: Chat only, no controls; use `wm run` or Resume in platform to type into it.

Each machine card has a History tab: the machine's recent conversations (title, folder, last activity), read live from the Mac and never stored on the server. Continue opens the New session form with the machine and folder fixed and the conversation to resume.

## Telegram

The bot serves the owner's chat only; anything from another chat or user is dropped in silence. A screen is a message you pulled: a button press edits the screen it is on, a command sends a fresh screen at the bottom and deletes the previous command screen. Every press is answered once; a slow one (History reads the Mac) shows a loading line first.

**Commands** (the menu is set at start-up): `/home` counts and shortcuts, `/inbox` sessions that need input, `/sessions` active sessions, `/new` start a session (or send any plain text as the prompt), `/history` continue a past conversation, `/machines` machines, accounts, agent, `/settings` quiet hours and notifications, `/help`. `/start s<id>` and `/start m<id>` open that session's or machine's card, `/start inbox` the inbox; a bare `/start` is Home.

**Screens.**

- *Home* - counts of sessions needing input, running and idle (by display state, so a session on an offline machine counts as "state unknown"), a line per machine, and a fixed button grid: Needs input, Running, All sessions, History, New session, Machines, Settings, Refresh. A zero count still shows "(0)".
- *Sessions list* - the filters Input, Running, Idle, Active, Ended, a row of machines to narrow it, pages of eight; a row opens the session card.
- *Session card* - state, machine, account, model, folder, last report. Buttons follow the state: Type and Stop on a live session, the answer buttons of an open dialog, Reply for an `ask`, Resume and Resume with message on an ended one (an external or `wm run` session without a model of its own asks for one first), Open in panel, Refresh, Back, Machine, Home. Stop asks first; a session started outside the platform is read-only.
- *Machines* - the list and a card per machine: agent and cswap versions, accounts with Switch buttons (each asks before switching), its sessions, and, when it has a watchdog, Restart, Stop, Start (each asks first) and Update (asks for the tag). A second Restart pressed from the same card later posts again; a double tap of one Confirm posts once.
- *History* - the machine's recent conversations, read live from the Mac through the panel; Continue starts one as a new platform session (once per card), a conversation already running offers its card, one that ended offers Resume.
- *Settings* - quiet hours (off, 22-08, 23-07, 00-08; in the window every message arrives without sound) and a level per notification kind: normal, silent or off. Needs input, Failed and Machine not responding never go off. Core applies the settings when it claims a notification, so the screen always shows core's own state.

**Prompts.** Some buttons send a message asking for a reply (a force-reply): type into a session, resume with a message, the tag to update an agent to, and the first message of a new session. The prompt's first line is its whole state, so the reply is routed by reading it back; send the reply to that message. A reply to a session notice types into that session, and a reply to an ended session's message gets "cs-N has ended." with [Resume with this message].

**What an error line means.**

- "Core is unreachable" (with "not sent", "not stopped", "not resumed" or "settings unchanged") - the bot could not reach core; nothing was done. Retry when core is back.
- "Core refused: ..." - core answered with a refusal and gave its reason; the same text is toasted on an action.
- "Panel is typing - not sent", "<machine> is offline - not sent", "Panel unreachable - not sent" - see Troubleshooting.
- "Already sent" - that confirm was already acted on (a double tap); to repeat the action press it again on its card.
- "May not have started - check /sessions" - Continue's request may have reached core without an answer; look in `/sessions` before pressing again.
- "Unknown button" - the button is older than the bot's grammar (an old message); open the screen again.
- "Telegram is busy - try again in Ns" - Telegram rate-limited an edit.

A test (`telegram/tests/test_buttons_reachable.py`) renders every screen over worlds of 0, 1 and 2 machines and 0, 1, 9 and 17 sessions and checks that every button reaches a handler with `callback_data` under 64 bytes.

## Troubleshooting

**Machine offline.** The panel calls a machine offline when its last heartbeat is older than 60 s. On the Mac:

```bash
launchctl print gui/$(id -u)/com.murygin.workflow-murygin.agent
ls -l ~/.local/state/workflow-murygin/agent.alive
tail -n 50 ~/.local/state/workflow-murygin/agent.log
```

If the job is not loaded, run `wm install` (or Start from the Watchdog section). If the alive file is older than a minute while the job is loaded, the agent is stuck: Restart from the panel, or `launchctl kickstart -k gui/$(id -u)/com.murygin.workflow-murygin.agent`. If `agent.crashloop` exists, read it, fix the cause, then Start. A Mac that is asleep, shut down or showing the FileVault login screen runs no LaunchAgent (they are per-user, in the GUI domain): log in once after a reboot of an unattended Mac. Silence never marks a session failed; its state is shown as unknown while the machine is offline.

**"The machine did not answer in 15 s" or HTTP 504 "machine unreachable" on a folder browse.** The request reached core but the agent did not pick it up in time: the machine is asleep, offline or its agent is stuck. Check as above, then try again. The same 504 on the History tab reads "Machine did not answer - try again"; 503 reads "Machine offline".

**"Panel is typing - not sent" (Telegram).** A reply was not typed into the session because the panel's terminal holds the writer claim (someone is typing there). Finish or release it in the panel, or wait for the claim to lapse after 60 s idle, then reply again.

**A chat that stops updating.** Reload the page: the session page re-attaches and replays what it missed. If the Mac was offline, the chat catches up when it returns.

**Telegram says "not sent" with another reason.** "<machine> is offline - not sent" and "Panel unreachable - not sent" are what they say; check the machine as above or the panel app in Coolify.
