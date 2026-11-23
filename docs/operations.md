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
   tether pair <code> --server https://agents.murygin.app
   ```

   The credentials land in `~/.config/workflow-murygin/credentials.json`.
4. Install the hooks and the LaunchAgents:

   ```bash
   tether install [--watchdog] [--alias]
   ```

   `tether install` needs `tether` on PATH and a paired machine. It writes:
   - the fast-path hook script `~/.local/state/workflow-murygin/bin/wm-hook-fast`;
   - the hook entries in `~/.claude/settings.json` (thirteen: `SessionStart`, `UserPromptSubmit`, `PermissionRequest`, `PermissionDenied`, `PostToolUse`, `PostToolUseFailure`, `Elicitation`, `ElicitationResult`, `Notification`, `Stop`, `StopFailure`, `SessionEnd`, and `PreToolUse` for `AskUserQuestion`), merged without touching any hook of yours or any key outside `hooks`; before the first write it saves the old file as `settings.json.wm-backup-<UTC time>` next to it;
   - the agent LaunchAgent `com.murygin.workflow-murygin.agent` in `~/Library/LaunchAgents/`, loaded in the `gui/<uid>` domain;
   - with `--watchdog`, a second LaunchAgent `com.murygin.workflow-murygin.watchdog`, and a note to core that this machine has a watchdog (the panel then shows the Watchdog section for it);
   - with `--alias`, the line `alias claude='tether run'` in `~/.zshrc`.

   Re-running `tether install` is safe: our hook entries are replaced in place, and a job you stopped from the panel stays stopped.

## cswap, first use at the console

If the Mac uses cswap for several accounts, check once that the agent can read them: Settings > Accounts > Check cswap Access in the Mac app, or `tether tools prepare cswap` in a Terminal at the Mac. The app shows how many accounts this login session reads and when the agent last read them; the command prints the count and the active account. On the MacBook no Keychain prompt appeared: a Keychain item made by `/usr/bin/security` is read without a prompt both from the app and from a LaunchAgent. Over SSH the check refuses ("Run this from the Mac's own screen").

Only when the check fails, or `tether doctor` reports "The agent reads cswap" as failing, do this once while sitting at the Mac. A Keychain access prompt appears only on the console, never over SSH or from a background job, so a call from the launchd context would block unanswered.

```bash
cswap list --json
cswap switch <number>
```

Run `cswap list --json` from a Terminal started from the login session, answer the prompt with Always Allow, then run one `cswap switch` by hand to the account that is already active (or back and forth once). After that the agent's own calls (each limited to 30 s) pass without a prompt; run the check again. A cswap switch changes the account of every claude on the Mac.

## Update

Machines > the machine's Watchdog section > Tag, then Update. The tag is a release tag in the form `vX.Y.Z` (anything else is refused). The watchdog runs `uv tool install` from the same source the agent was installed from, restarts the agent, reports the result and re-executes itself as the new code. Update needs the watchdog: a machine installed without `--watchdog` is updated by running `uv tool install` again by hand and then `tether install`. At the Mac, agent 0.5.0 and later also update with `tether ctl update <tag>` (no watchdog or server needed: it installs the tag from the same source and restarts the agent, and the watchdog when it runs); the Mac app offers this as Update Agent when the agent is older than the app.

## The watchdog

The Watchdog section of a machine shows its last beat, version and last command, and has:

- **Start** - enables the agent job and starts it, and removes `agent.crashloop` if the fuse had stopped it.
- **Stop** - disables the job and boots it out; the agent stays stopped until Start (also across `tether install`).
- **Restart** - removes `agent.crashloop` if the fuse had stopped the agent, then `launchctl kickstart -k` of the agent. Refused when the job is not loaded (use Start).
- **Update** - see above.

Independently of the panel, the watchdog restarts an agent whose alive file has gone stale or whose heartbeat core reports as too old, within a restart budget; when the budget is spent it gives up and says so.

## Moving from 0.5.0

The agent of 0.5.0 is the old-named uv tool; from 0.6.0 it is the `tether` tool, and `~/.local/bin/wm` stays as a second name for the same program.

1. Update from the panel: the machine's Watchdog section > Tag `v0.6.0` > Update. The watchdog installs the `tether` tool and points `~/.local/bin/wm` into it. It installs from the source in the old tool's uv receipt, which still names the old repository URL and works only through GitHub's redirect (core's `WM_AGENT_INSTALL` is what the panel's Add machine dialog shows for a new install; it must name `git+ssh://git@github.com/v-murygin/tether.git@<tag>#subdirectory=agent`).
2. Remove the old tool folder by hand:

   ```bash
   rm -rf "$(uv tool dir)/workflow-murygin"
   ```

   Never run `uv tool uninstall workflow-murygin`: it deletes `~/.local/bin/wm` although that link now points into `tether`. The LaunchAgents, the hooks of every running claude and the fast hook then fail, the last one silently.
3. Point the new tool's receipt at the new repository, so a later Update does not depend on the redirect. Check it:

   ```bash
   grep requirements "$(uv tool dir)/tether/uv-receipt.toml"
   ```

   The line must name `v-murygin/tether`. If it still names the old URL, install once from the new one (same version, no restart needed):

   ```bash
   uv tool install --force 'git+ssh://git@github.com/v-murygin/tether.git@v0.6.0#subdirectory=agent'
   ```
4. Quit the old app (the agent keeps running). Install Tether.app (Mac app below), then move the old app from `/Applications` to the Trash. Two copies with one bundle id leave LaunchServices to pick either.
5. In the app, Settings > Agent > Repair install > Repair once, which renders the LaunchAgents on `~/.local/bin/tether`.

## Going back to 0.5.0

After a Repair the LaunchAgents run `~/.local/bin/tether`, which points into the `tether` tool's environment. Install the 0.5.0 agent again and let its own install render the LaunchAgents on `wm`:

```bash
uv tool install --force '<0.5.0 install line>' && ~/.local/bin/wm install --watchdog
```

## Mac app

Tether for Mac (`mac/`) is a menu bar app for the Mac it runs on. It shows whether this Mac's agent runs and reaches the server, starts, stops and restarts it (also with the network down), keeps the Mac awake while sessions run (and, on a laptop, can keep it awake with the lid closed), switches the active cswap account, renames the Mac, connects it to the server without a code, updates itself, checks, installs and updates the agent's tools, and puts the manual steps of this page behind buttons. It reads only the agent's files `status.json` and `watchdog.json` and runs `tether` subcommands with `--json`: it talks to the server only through `tether` (never itself), never opens `credentials.json` and holds no secret. The only privileged step is the lid setting, which macOS asks you to allow each time (see Lid closed below). It needs agent 0.5.0 or later; with an older agent it says so and points to the panel's Watchdog section, where the update is done.

**What quitting does.** Nothing to the agent. The agent and the watchdog are the LaunchAgents `tether install` loaded, and the app is never their parent (the launcher is): Quit ("The agent keeps running"), a crash or deleting the app leaves them running, and the panel and Telegram keep working. Only a confirmed Stop Agent stops the agent.

**Install.** Each release from 0.5.0 on carries a notarized disk image and its checksum. The repo is private: download with an authenticated `gh` (or a browser signed in to GitHub). In Terminal:

```bash
d=$(mktemp -d) && gh release download v0.6.0 -R v-murygin/tether -p 'Tether-*.dmg*' -D "$d" \
  && cd "$d" && shasum -a 256 -c Tether-0.6.0.dmg.sha256 && open Tether-0.6.0.dmg
```

`shasum` must print `Tether-0.6.0.dmg: OK`; on anything else stop and download again. Drag Tether onto Applications in the window that opens (replace the old copy on an update), eject the disk image and open the app. The app and the disk image are signed with the Developer ID, notarized and stapled, so Gatekeeper opens a `gh` download without a warning, offline too. A browser download is quarantined; macOS may ask once to confirm opening an app downloaded from the Internet. `spctl -a -vv -t exec /Applications/Tether.app` prints `source=Notarized Developer ID`. Settings > General > About > How to update the app shows these lines for the version to install.

First open on a Mac that already runs the agent:

1. Update the agent to the app's version first: the watchdog's Update with the tag, or Update Agent in the app. An agent older than the app with no JSON commands has no Update Agent button: update it from the panel's Watchdog section.
2. Allow notifications when macOS asks (General > Notify me about agent problems).
3. The app registers itself to open at login; General > Open at login says "Needs your approval" with Open Login Items when macOS wants a click there.
4. Settings > Agent > Repair install > Repair, once: `tether install --watchdog`, which rewrites the hooks in `~/.claude/settings.json` (backup first), the fast hook and the LaunchAgents. Safe to run again.

On a Mac with no agent yet, Settings > General > Set up this Mac walks the steps of Install on a Mac above in order: the tools, the install line from the panel's Add machine dialog, the pairing, the LaunchAgents.

**Login Items and the launcher.** The agent and the watchdog start through a small program inside the app, `Tether.app/Contents/MacOS/agent-launcher`, so System Settings > General > Login Items & Extensions lists them as one item named Tether under Allow in the Background, with the app's icon (the app itself is a second Tether row under Open at Login). On the first start macOS posts "App Background Activity" for Tether. Keep it on. Without the launcher (the app is not in Applications, or the launcher was turned off) macOS names a LaunchAgent after its program and lists two "tether" items (two "wm" items before the first Repair install on 0.6.0).

- **Updating the choice.** The app offers it only when it sits directly in `/Applications` or `~/Applications` and its launcher passes the check below. Settings > Agent shows "Show the agent as Tether in Login Items" with Update Login Items..., "The agent starts through another copy of Tether" with Use This Copy..., or, once it is in use, "Starts through Tether" with Start Without Tether.... Each asks first and restarts the agent and the watchdog once; sessions keep running in tmux and the panel reconnects in a few seconds. The confirm's default button is the action, not Cancel. From a Terminal: `tether install --watchdog --launcher <path>` or `--no-launcher`.
- **The choice sticks.** `tether install --no-launcher` is remembered: later installs and Repair keep starting `tether` directly. `--launcher <path>` clears it again. The launcher must be signed with this developer's Developer ID and carry the Tether launcher identifier; `tether install` refuses one that does not verify and says why.
- **Before you delete Tether.** The plists name the launcher inside the app. Switch back first: Settings > Agent > Start Without Tether..., or `tether install --watchdog --no-launcher`. If the app is deleted or moved anyway, the watchdog notices after two passes, rewrites both plists to fall back (to `tether` directly, unless another installed Tether's launcher verifies) and restarts the agent; if the watchdog is not running, nothing starts until you run `tether install --watchdog` (over SSH too), which falls back the same way by itself. A cleaner app such as AppCleaner may offer to remove "related files" when the old Workflow Murygin.app or Tether.app goes to the Trash: press Close. Its list includes `~/Library/LaunchAgents/com.murygin.workflow-murygin.agent.plist` and `.watchdog.plist`, and removing them stops the agent.
- **Every reinstall** of `tether` (an update, Repair install) can make macOS post "Background Items Added" again; that is expected. A Stop disables the job in launchd, not in Login Items: `launchctl print-disabled gui/$(id -u) | grep -e com.murygin.workflow-murygin.agent -e com.murygin.workflow-murygin.watchdog` shows `=> disabled` until the next Start.
- **The Login Items toggle.** Turning Tether off in Login Items & Extensions makes launchd stop both jobs, and launchctl cannot tell the agent why. The app reads the toggle: it shows "macOS blocks Tether's background items" with Open Login Items and disables Start, Update Agent, Repair Install, Install Watchdog and the Login Items buttons, so it never switches the jobs back on behind your back. `tether install` and `tether ctl start` from Terminal cannot see the toggle and start the jobs anyway, and so does a remote Start or Update sent from the panel or Telegram; they then run only until the next login. Turn Tether back on in Login Items.

**Privacy with the launcher.** macOS asks on behalf of Tether.

1. A first read of a protected folder (Desktop, Documents, Downloads, iCloud Drive, external disks) shows `"Tether" would like to access files in your Documents folder.` One prompt covers both jobs, the tmux server and everything in it. A read blocks until it is answered; the panel's folder browser gives up after 15 s. A prompt can come back once per folder.
2. A grant to Tether outlives Python and Homebrew upgrades and agent updates: it follows the launcher's signature, not a Homebrew `Python.app`.
3. A grant to Tether covers everything the agent starts: the tmux server, every Claude Code session the panel or Telegram starts, and every tool those sessions run. Full Disk Access for Tether is Full Disk Access for every remote session. A tmux server started first from Terminal (`tether run`) carries Terminal's identity instead, and its sessions inherit that.
4. Anything running as you can start the launcher with its own script as the program to run (the path is writable by you) and so borrow Tether's grants. That is no worse than the grant to Python, which every Python script borrows, but it is real.
5. Prefer folders outside Desktop, Documents and Downloads. If the agent needs one of them, allow that folder when macOS asks. The Agent tab, under the Login Items row, says so and has Open Privacy Settings (the Full Disk Access pane). The app never asks for Full Disk Access for itself and needs none.

**The menu.** The icon shows the worst state: a problem, stopped, not connected to the server, a session waits for you, sessions running, or running. The menu has a banner with one button when something needs you (Set Up This Mac; Clear and Start after the crash-loop fuse; Start Agent or Restart Agent when the agent is not running; Pair Again when the server refused this Mac's token; Update Agent or How to Update when the versions differ; Tether N is available with Update Tether; "N problems found" from `tether doctor`), then the machine and its state, the server and panel link lines, up to five live sessions (each with Open in Panel and Attach in Terminal, which opens Terminal on `tmux -L wm attach -t cs-<id>`), the cswap accounts with how much of their 5 h and 7 d windows is used (the active one has a checkmark; choosing another asks first, see Accounts below; Settings > Accounts can hide the section), the keep-awake line, and Open Panel, Start Agent, Stop Agent, Restart Agent, Settings and Quit. Stop asks first; Restart asks while sessions run. Start, Stop and Restart are `tether ctl`, local launchctl calls, so they work with the Mac offline and without the watchdog.

**Settings.** General (setup, the icons, open at login, notifications, versions), Agent (Run the agent, Restart, the crash-loop fuse with Clear and Start, the watchdog, versions, Repair install, Folders the panel can use), Connection (server, heartbeat, panel link, pairing), Accounts (cswap; see the section above), Power, Tools, Diagnostics (the `tether doctor` checks with a fix button per failure, the logs, Copy Diagnostics). The app's own settings are in `defaults read com.murygin.workflow-murygin.app`.

**Notifications.** While it runs, the app notifies once per episode when the agent has not run for 2 minutes, the crash-loop fuse trips, the server has been unreachable for 5 minutes, the server refuses this Mac, the watchdog gave up or has not run for 3 minutes, and once when the agent is back. The same notice at most every 30 minutes, at most 6 an hour, none in the first 3 minutes after the app starts or the Mac wakes, and none for a state you caused from the app.

**The way back.** Settings > General has Show in menu bar and Show in Dock; both can be off (it asks first, Hide Both). Then:

1. Open the app again from Applications or Spotlight: it opens Settings at General, whatever the toggles say; so does a launch while it is not running with both off. This also covers a menu bar item hidden in System Settings > Menu Bar (macOS 26 and later), which the app cannot see.
2. In Terminal, turn the menu bar icon back on, then open the app:

   ```bash
   defaults write com.murygin.workflow-murygin.app showInMenuBar -bool true
   open -a Tether
   ```

**Keep awake.** Settings > Power. The setting lives in `config.toml` `[keep_awake]`, and the agent applies it within 5 s, so it works with the app closed:

- When: Off, While sessions run (the default: a session counts while its tmux pane is open, also while it waits for your reply, and the Mac stays awake 2 minutes after the last one ends), or Always while the agent runs (needed for scheduled runs and remote starts: a schedule never starts on a sleeping Mac).
- Power, on a laptop: Only on power adapter (the default) or On battery too.
- Display: Let the display sleep (the default) or Keep the display on. A dark display stops nothing.

The agent holds the Mac awake with a child `caffeinate -i -w <agent pid>` (`-d` added for Keep the display on), which exits with the agent, also on a crash. `pmset -g assertions` lists it. Without the app: `tether config set keep_awake.when off|sessions|always`, `keep_awake.power ac|any`, `keep_awake.display allow|on`. The Power tab also shows this Mac's own sleep settings from `pmset` and what else holds it awake; change those in System Settings > Battery (or Energy).

**Lid closed.** Keep awake cannot stop a closed MacBook from sleeping: macOS forces that sleep, and everything stops (the agent, your sessions and their connection). A closed MacBook keeps running in closed-display mode (on power, with an external display); Settings > Power > Lid closed (laptops only) adds the system-wide setting `pmset disablesleep`. Measured on this MacBook: with the lid closed it slept within seconds, on battery and on power, even with keep awake on; with "Stay Awake with Lid Closed" on it kept running with no pause, on power and on battery.

- **Stay Awake with Lid Closed...** first explains the risk and asks Continue or Cancel (Cancel is the default); then macOS asks you to allow administrator access for Tether, with Touch ID or the password. Each change asks again; there is no remembered window. **Undo...** (also in the menu while it is on) goes straight to that prompt. The app runs exactly `pmset disablesleep 1` or `0` and nothing else, and reads the result back from `pmset -g`. Without the app: `sudo pmset disablesleep 1` and `sudo pmset disablesleep 0`.
- The row reads "Lid: the Mac sleeps when you close it", "Lid: the Mac stays awake when you close it, on battery too (pmset disablesleep 1)" or "Lid: not known".
- A closed MacBook in a bag or on a soft surface can overheat, and on battery it runs until the battery is empty: undo it when you no longer need it.
- Whether the setting survives a restart has not been measured; check Settings > Power after a restart rather than assuming.

**Tools.** Settings > Tools lists what the agent uses (`tether tools`): Claude Code, tmux, uv and git (required), cswap and gh (optional), plus Claude Code's hooks and `tether` itself, each with its version, path, how it was installed and its actions. Install and Update first show the vendor's exact command and run it as you, without administrator rights; the output streams into a sheet with Stop and never leaves the Mac. One action runs at a time. Homebrew, the Claude Code sign-in and the gh sign-in are only copy lines (Copy, Open Site). The tab checks for newer versions when it opens if the last check is older than 6 hours (Check Now does it at once; `tether tools latest`): a tool with a newer version says "Update available: 2.1.330 -> 2.1.341" and offers Update.... The confirm shows the vendor's exact command and also has Open in Terminal, which runs the same command in a Terminal window (same lock, same catalog) instead of in the sheet. git and Homebrew update with macOS and themselves. Without the app: `tether tools`, `tether tools run <tool> <action>`.

**Accounts.** Settings > Accounts shows each cswap account's used percent and reset time, with a Switch... button per inactive account; the menu's Accounts section does the same. The confirm says the switch changes the Claude account of every Claude Code session on this Mac, also the ones running now. It runs `tether accounts switch <number>`; the new checkmark appears within about 20 s. The toggle "Show accounts in the menu" hides the section in the menu only.

**Renaming the Mac.** Settings > Connection > Rename... (or Rename in the panel's machine header) sets the name the panel and Telegram show: `tether machine rename <name>`. It must be unique among machines. The menu follows within 15 s.

**Connect.** Settings > Connection > Connect... (also the setup card's Paired step) asks the server to add this Mac under a name, with no code to copy: `tether join --server <url> --name <name>`. The app shows an 8-character code; in the panel's Machines page the request appears as "New Mac ... wants to connect". Approve it only if it shows the same code, and deny anything you did not start. A request ends after 10 minutes; at most 3 can be open and 10 can be made an hour. After approval the Mac saves its token and the app installs or restarts the agent. If that is not possible, "Pair with a Code Instead..." is the code path above (`tether pair <code> --server <url>`). A Mac that is already paired shows Connect Again..., which warns that it becomes the machine you approve and the old entry stays in the panel until you remove it.

**Updating Tether.** Settings > General > About checks GitHub once a day while the app runs (and on Check for Updates) with `gh release view`; it needs the GitHub CLI installed (Tools) and signed in (`gh auth login` in Terminal). An automatic check that fails stays silent; a manual one shows the reason. Update to <version> downloads the disk image and its checksum, checks the checksum, `spctl` and the app's signature and bundle id, stages the new app next to the old one, checks it again and swaps it in one step; then "Tether <version> is ready" offers Relaunch or Later (the swap finishes at the next quit). The agent keeps running throughout. After the swap these stay as they were: the app's settings, Open at login, notification permission, folder and Full Disk Access grants and the Login Items row; macOS posts no new notice. A download that is not notarized or not signed by Tether's developer is refused and nothing is changed.

**Pairing link.** After Machines > Add machine shows the code, a desktop Mac browser also offers "Open in Tether". It opens Settings > Connection with the Pair sheet filled in ("Pair this Mac with agents.murygin.app?"); nothing pairs until you click Pair. Only a link to `https://agents.murygin.app` with an 8-character pairing code is accepted; anything else is refused with its reason and fills nothing. On a Mac that is already paired the app first warns that the new code pairs it as the machine you just created (the old entry stays in the panel until you remove it there). By hand: Settings > Connection > Pair (`tether pair <code> --server <url>`); the app then restarts the agent or installs the LaunchAgents.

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
| `~/.local/state/workflow-murygin/attachments/cs-<id>/` | files sent from the panel to one session (see Attachments) |
| `~/.local/state/workflow-murygin/agent.crashloop` | present when the crash-loop fuse stopped the agent |
| `~/.local/state/workflow-murygin/status.json` | the agent's own state, rewritten every few seconds; read by `tether status` and the Mac app |
| `~/.local/state/workflow-murygin/watchdog.json` | the watchdog's last pass and action; read the same way |
| `~/.local/state/workflow-murygin/bin/wm-hook-fast` | the fast-path hook script |
| `~/Library/LaunchAgents/com.murygin.workflow-murygin.agent.plist` and `...watchdog.plist` | the two LaunchAgents |

The tmux server of the platform sessions runs on its own socket `wm`. When claude exits the pane stays until core has the end: a session you stopped is closed then, one that exited or crashed 10 minutes later, so its last screen can still be read with `tmux -L wm attach -t cs-<id>`.

## Inside a session

- Attach to a platform session in a terminal: `tmux -L wm attach -t cs-<id>` (the id is the session id the panel shows). Detach with the tmux prefix and `d`; do not exit the pane.
- `tether run [claude arguments]` - start claude through the agent so it is tracked as a platform session of this Mac and attached in your terminal. When the agent is not running or the Mac is not paired it starts the real `claude` directly and says so. With `--alias` the plain `claude` command does this. Every argument goes to claude, except a first `-h` or `--help`: that prints `tether run`'s own usage and starts nothing (so with the alias, `claude --help` does too; `command claude --help` is claude's own help).
- `tether ask <text>` - from inside a session, ask the owner a question: it arrives as a needs-input message (up to 4000 characters).
- `tether report --status done|failed --summary-file <file> [--attach <json file>...]` - from inside a session, file the session's one report (summary and JSON attachments; each file up to 64 KB, the whole report under 800 KB).
- `tether meta key=value...` - from inside a session, attach short labels to it (keys `[a-z][a-z0-9_]{0,31}`, values up to 200 characters).

`tether ask`, `tether report` and `tether meta` find their session by walking up to the nearest claude process and fail with a message when run outside one. Each one, and `tether` itself, prints its usage for `-h` or `--help` and does nothing else.

## Chat and History

A session's page has a Chat tab and, for live sessions started through the platform or `tether run`, a Terminal tab and the controls; an ended session shows Chat only. On a phone the Chat tab opens first; the last tab chosen is remembered in the browser. A session started outside the platform (plain `claude` without `tether run`) is read-only: Chat only, no controls; use `tether run` or Resume in platform to type into it.

Each machine card has a History tab: the machine's recent conversations (title, folder, last activity), read live from the Mac and never stored on the server. Continue opens the New session form with the machine and folder fixed and the conversation to resume.

## The session page: composer, chips and live facts

These need an agent of 0.4.0 or later on the session's Mac (see Version gate) and a live platform or `tether run` session; an external session shows only what the transcript carries (the gauge and the todo bar).

- **Mode chip** (writer only). Picking a mode sends Shift+Tab presses to the pane (at most six) and shows the mode read back off the screen. It says why when it cannot: the mode is not in this session's cycle (it was started without it), a dialog is open, the screen could not be read, or the Mac did not confirm. A mode the Mac's `forbidden_modes` config lists is never reachable from the panel.
- **Model and effort chip.** The platform never types `/model` or `/effort`: Claude Code would save either as the Mac's own default. A pick asks first and then restarts the session: stop, wait for it to end, resume the same conversation with the new model or effort. Offered only while the session is idle or waiting for you, so no turn is cut. Its progress and outcome show under the session header; a refused resume shows core's words. Until a reply on the new model arrives the chip says "next reply".
- **Context gauge.** A ring with the percentage of the context window used, an estimate from the last reply's token counts in the transcript: muted below 70 %, warning from 70 %, bad from 90 %. Hidden until there is a reply, and after a compaction until the next one. The window is 1,000,000 tokens for the current models and for a model id ending `[1m]`, otherwise 200,000.
- **Todo bar.** Above the composer while the agent's todo list has open items: "3 of 7" and the item in progress; tap for the whole list.
- **`/` and `@` autocomplete.** `/` at the start of the box lists built-in commands plus the Mac's commands and skills (user, project and enabled plugins; names and one-line descriptions only, never file bodies); `@` lists files under the session's folder (in a git work tree the tracked and untracked files that are not ignored, else a walk to depth 8 that skips `.git`, `node_modules`, `.venv`, `dist` and `build`). A built-in that opens a menu in the terminal says so. The lists read the Mac live and show "Mac offline" or "No answer from the Mac" when it cannot. A message that is a single `/word` is sent only when the word is a command's exact name: Claude Code would run its menu's top entry for a partial one (`/hel` ran `/help`). Send or Cmd+Enter with the list open puts the highlighted command in the box instead, and without one the note says "Pick a command from the list - /hel is not one". `/model` and `/effort` are never sent, with words after them or not: typed, they would save the Mac's default model or effort; the note says "Change the model with the model chip - it restarts the session safely".
- **Drafts.** Text typed and not sent stays in this browser for 30 days, per session; a list row with a draft shows a pen mark. Nothing is sent to core.
- **Unread.** A blue dot on a session row that went idle or ended since you last looked; opening it marks it read, and the Filters popover has "Mark all read". Per browser.
- **Copy.** A message, a command and a code block each have a Copy key: on hover or focus with a mouse, a half-second press on a phone.
- **Mermaid.** An assistant ` ```mermaid ` block is drawn as a diagram (sanitized, no scripts or links) with "Show source"; over 20,000 characters or a diagram Mermaid cannot draw stays a code block with a note.
- **Command palette and shortcuts** (a mouse or keyboard, not a phone). Cmd+K (Ctrl+K elsewhere) searches sessions and actions; `N` new session, `/` search the list, Alt+Up and Alt+Down the previous and next session, `?` lists them. They are ignored while you type in a field or the terminal, except Cmd+K.

## Attachments

The paperclip in the composer, a pasted image or a file dropped on it sends files from the phone or browser to the session's Mac; the agent's absolute path to each lands in the message box, and Claude reads it with its Read tool.

- Allowed: images (PNG, JPEG, GIF, WebP) and `.pdf .txt .md .log .json .csv .yaml .yml .diff .patch`. At most 10 files per message; an image is at most 5 MB after the browser shrinks it (long edge over 2000 px becomes 2000 px, re-encoded as JPEG at 0.85, a PNG with transparency kept as PNG while it fits); any other file at most 10 MB; the panel refuses a request over 20 MB. An iPhone HEIC the browser cannot read is refused ("pick Most Compatible or a screenshot").
- Writer only, a live platform or `tether run` session, agent 0.4.0 or later. The chip says "Mac offline", "Too large", "Not this kind of file" or "Upload failed - try again" (with Retry).
- The bytes go panel to agent in chunks and are never stored by core or Postgres and never logged. They land in `~/.local/state/workflow-murygin/attachments/cs-<id>/` (folder 0700, files 0600, named `<8 hex>-<sanitized name>`), only for a session this agent runs. The folder is at most 100 MB per session.
- Every start, resume and fork grants that folder with `--settings '{"permissions":{"additionalDirectories":[...]}}'`, so Claude reads an attachment without a permission prompt and the start asks nothing. (0.4.0 passed `--add-dir`, which Claude Code 2.1.330 answers with an "Adding a new directory" trust dialog on every start; see spike S4b.) A session started before 0.4.0, or a `tether run` session whose own arguments carry `--settings`, lacks the grant: its first Read of an attachment asks, and shows as needs input.
- The agent deletes files older than 7 days, and the empty folders of sessions it no longer runs, every hour; a folder nothing was uploaded to goes as soon as its session's pane is closed. An upload idle for 60 s, or open when the channel reconnects, is deleted.

## Changes

A third tab, Chat | Terminal | Changes (Chat | Changes for an ended or external session), shows what the session changed in its folder's git repository: the repo and branch, "4 files, +120 -33", and one row per file with its status letter, path and counts; tap a row for its diff. It loads when opened and refreshes when the session goes idle or ends, and every 30 s while it runs. Session info carries the same summary.

- Read live from the Mac by the agent (`git status`, `git diff --numstat`; at most 500 files; an untracked file's lines are counted over its first 1 MB). A diff is cut at 512 KB ("Diff cut at 512 KB - open it in the terminal"). Every git call is read-only, never takes the index lock a running session may need (`GIT_OPTIONAL_LOCKS=0`) and times out after 10 s.
- The diff text is file content: it travels panel to browser only, never to core, and is never logged.
- States: "Not a git repository", "No changes", "Mac offline", "No answer from the Mac - Refresh".

## Worktrees and their removal

"New worktree" (New session, Fork, Duplicate and schedules) starts the session in its own git worktree so parallel agents in one repository do not collide: a new branch `wm/cs-<id>` made from the repository's last commit (uncommitted changes are not in it), checked out at `<repo>/.claude/worktrees/cs-<id>`. The same subfolder as the chosen folder is used inside it. The agent adds `/.claude/worktrees/` to the repository's `info/exclude`, so the main tree's status stays clean. A folder that is not in a git repository, or a repository with no commit, is refused. Session info shows "Worktree - wm/cs-<id>", its path and a Copy key.

**Automatic removal.** A worktree must not pile up. 24 hours after its session ended, core asks the Mac to remove it (a Mac that is offline or does not answer is asked again hourly). The agent removes it only when all of these hold: no uncommitted changes, its branch has no commits beyond the commit it was made from, no other session is working in it, and it holds no ignored file a tool cannot make again. A `.env` or notes are such files; `node_modules`, `.venv`, `venv`, `dist`, `build`, `__pycache__`, tool caches, `.next`, `target` and `.DS_Store` are not. Otherwise the worktree is kept, not asked about again (until the session is resumed and ends again), and Session info and the Telegram session card flag it "has changes" (Telegram: "Worktree kept - has changes"). The branch is always kept. A scheduled run's worktree follows the same rule, so a schedule with a worktree does not fill the disk. The cleanup sends no notice.

**Manual removal.** Session info > Remove worktree on an ended session (Confirm "Remove the worktree of cs-12?"): the folder goes, the branch stays, and git refuses while there are uncommitted changes. It never forces. Git still deletes ignored files, so the result says "Removed - deleted ignored files: .env, ..." when any went (and a refusal because of uncommitted changes also names the ignored files it would have deleted). Core refuses with "Another session works in this worktree" (409) while a live fork works in that folder (a fork keeps its source's folder). After removal Session info says "Worktree removed", and Resume is refused with "Its worktree was removed - Duplicate it instead".

## Archive

An ended session can be archived (a running one cannot: "A running session cannot be archived"): it leaves the Ended and All lists and the Telegram ended list, and the Archived view lists it. A resume brings it back. The panel offers Archive beside Resume on an ended session, in Session info and in the row menu; the Ended list has "Archive all ended" (asks with the count) and a final "Show archived (N)" row. Telegram: Archive and Unarchive on an ended session's card, and an Archived list reached from the Ended list.

## Web push

The panel pushes the same notices Telegram gets, to a phone or computer that installed it, even when Telegram is muted. The text is end-to-end encrypted to the browser (Web Push, no third-party account); the push service sees only timing and size.

**What is pushed.** A notice whose kind is at the level `normal` in Telegram settings right now (a `silent` kind, a notice in the quiet hours and an `off` kind are not pushed: a push always makes a sound), that was not suppressed and is under 10 minutes old, so a long outage or deploy never floods the phone. The notification shows the title and the text cut to 200 characters; a later one for the same session replaces the earlier. A tap opens or focuses the panel on that session (the Machines page for a machine notice).

**Setup, once.** Make the VAPID key pair on the owner's Mac without printing it, set the panel's variables from the file (names in [deploy.md](deploy.md)), and redeploy the panel:

```bash
uv run --with cryptography python - <<'EOF'
import base64, os
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric import ec

def b64(raw):
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()

key = ec.generate_private_key(ec.SECP256R1())
public = key.public_key().public_bytes(serialization.Encoding.X962,
                                       serialization.PublicFormat.UncompressedPoint)
private = key.private_numbers().private_value.to_bytes(32, "big")
path = os.path.expanduser("~/.credentials/tether.env")
with open(path, "a", opener=lambda p, f: os.open(p, f, 0o600)) as out:
    out.write(f"WM_VAPID_PUBLIC_KEY={b64(public)}\nWM_VAPID_PRIVATE_KEY={b64(private)}\n")
EOF
```

Keep the pair: a new pair makes every stored device unusable (each must turn push off and on again). Without both variables the panel's sender does not start and Settings says "Push is not configured on this panel"; a pair that does not match is refused at start-up with a log line.

**On a device.** Settings > Notifications on this device > "Push notifications on this device" asks for permission, subscribes this browser and lists it under Devices (with its last success and Remove); "Send a test" pushes one notice straight to this device, and tapping it opens Settings. On an iPhone, which pushes only to an installed web app and needs iOS 16.4 or later:

1. Safari > agents.murygin.app, pass Cloudflare Access.
2. Share > Add to Home Screen > Add.
3. Close Safari and open the panel from the new Home Screen icon.
4. Settings > "Push notifications on this device" > Allow; "iPhone" appears under Devices.
5. "Send a test"; it arrives within seconds.

If Allow was refused, change it in iOS Settings > Notifications. Before the panel is installed Settings says "Add the panel to the Home Screen, open it from there, then turn this on"; a blocked site says "Notifications are blocked for this site in the browser settings".

A device whose push service answers 404 or 410 is removed by core; one that fails 20 times in a row is dropped too. The panel logs only counts and status codes, never a title, text, endpoint or key.

## Schedules

A schedule starts a session on a machine at a set time or on a recurrence, with a prompt and the usual settings (folder, model, effort, permission mode, optional account switch and worktree), and tells you when it could not.

**Recurrence.** Once (date and time), every day, weekdays, selected days, every N minutes or hours (15 minutes to 7 days, counted from when the schedule was made or last re-timed), or monthly on a day 1 to 28 or the last day. Times are wall times in the schedule's time zone, America/New_York by default. A wall time that does not exist on a spring-forward day runs at the same time plus the gap (02:30 runs at 03:30); a repeated one on a fall-back day runs once, at its first occurrence. An interval ignores DST.

**What happens at the due time.**

- Normal: a session starts with the title "<name> - <local date and time>" unless the schedule has one, and a silent notice says "Scheduled: <name> started" (cs-N on <machine>). The session's own messages (needs input, failed, report) work as for any session.
- The machine is offline: the run waits (one waiting run per schedule; a further due becomes "skipped, still waiting for <machine>"). A start is never queued for a sleeping Mac. When it wakes, the run starts after the first heartbeat, if that is inside the catch-up window ("Run when the Mac is back within", default 12 h, 0 to 48 h; 0 means a start is only taken within a minute of the due time). Past the window the run is "missed" and you get one "Scheduled: <name> did not run" notice.
- The last run is still at work (starting, running, or waiting for your answer): the overlap setting decides. Skip (the default) records a skipped run and a silent notice; Wait holds a waiting run until that session goes idle at the prompt or ends (or the window passes); Run alongside starts anyway. A session idle at the prompt has finished its turn and never blocks the next run, so a daily schedule runs every day even when you leave its sessions open.
- Core was down across several dues: the earlier ones fold into one "N runs missed while core was down" run without notices; the latest due starts when it is inside the window, else it is missed with one notice.
- A start core refuses (a folder that is not allowed, a machine below 0.4.0 for a worktree) is a "failed" run and a notice. A machine that was removed fails the run and pauses the schedule. An agent that refuses the start ends the session as a failed start; the run stays "started" and shows that session's state.

**Changing a schedule.** Pause (`enabled: false`), a change of recurrence or time zone, and delete cancel a waiting run; no other edit does. A change of recurrence or time zone also restarts an interval's count and recomputes the next run. Resuming does not catch up the time spent paused. Delete hides the schedule and keeps its runs and sessions. "Run now" starts a run at once (the Mac must be online; overlap is ignored; the next scheduled run is unchanged).

**Where.** Telegram: `/schedules` and the Schedules button on Home list them; a card shows the settings, the next run and the last five runs, with Pause or Resume, Run now and Delete (each of the last two confirms once) and Open in panel. A session's card has a Schedule button with four presets (every day 09:00, weekdays 09:00, Mondays 09:00, every hour) and a link to the panel for anything else; a preset needs a session that has a first prompt. Settings has a level for "Scheduled runs" (started and skipped, written silent) and "Scheduled run missed", neither of which is locked on.

The panel: Schedules in the sidebar footer, in Settings > System (the way in on a phone) and in the Cmd+K palette. The list shows each schedule's rule, machine and folder, its next run or Paused / Finished / Waiting to start, a lamp for the last run and an Enabled switch. New schedule (`/schedules/new`) is the form with What, Where, How, When and "If it cannot run" groups and a live preview from the rule as you type it ("Next (New York time): ..."); its Account row offers "Keep the current account" (no switch: the run takes whatever account the Mac is on then) or a switch to one named account. Session info > "Repeat on a schedule" (a platform or `tether run` session with a first prompt) opens the form prefilled from that session: machine, folder (a worktree session's repository, with New worktree on), model, effort, mode, prompt and name. A schedule's page (`/schedules/<id>`) has Run now, Pause or Resume and Delete (Run now and Delete confirm), its Runs (time, status, the session it started with that session's state, and why a run waited, was skipped or was missed) and the same form to edit it; Save sends only what you changed. Every time on these screens, and on the Telegram card, is on the schedule's own clock, whatever the browser's or the phone's zone is; a zone other than New York is named in the rule's words ("Every day at 09:00 (Berlin)").

## Offline machine help

When a Mac is offline the panel says what to check, in the same words as Troubleshooting below: on New session when the picked machine is offline, at the top of the machine's page, and from "What to check" on the session's "Mac offline" line. It offers the watchdog's Restart (or Start, when the agent stopped after repeated crashes) only while the watchdog itself is beating, behind the usual confirmation, and has Copy keys for the two commands. Telegram's machine card for an offline machine carries the first two checks and "Watchdog alive - Restart below" when it is.

## Version gate

Features that need the agent's new frames or start arguments (the live mode chip, attachments, autocomplete, Changes, fork, worktrees and worktree removal) need agent 0.4.0 or later. The panel hides the chips, attach button, suggestions and Changes tab for a session on an older agent and says in Session info "Update the agent on <machine> for live mode switch, attachments, autocomplete and Changes". Core refuses a fork, a worktree start (also a schedule with a worktree) and a worktree removal for such a machine with "<machine> runs agent <version>; update it to 0.4.0 first" (an unknown version counts as older). Plain starts, archive, schedules and everything else work with any agent. Update an agent from the watchdog's Update (the release tag) or `uv tool install --force '<WM_AGENT_INSTALL>'`.

## Telegram

The bot serves the owner's chat only; anything from another chat or user is dropped in silence. A screen is a message you pulled: a button press edits the screen it is on, a command sends a fresh screen at the bottom and deletes the previous command screen. Every press is answered once; a slow one (History reads the Mac) shows a loading line first.

**Commands** (the menu is set at start-up): `/home` counts and shortcuts, `/inbox` sessions that need input, `/sessions` active sessions, `/new` start a session (or send any plain text as the prompt), `/history` continue a past conversation, `/machines` machines, accounts, agent, `/schedules` recurring sessions, `/settings` quiet hours and notifications, `/help`. `/start s<id>` and `/start m<id>` open that session's or machine's card, `/start inbox` the inbox; a bare `/start` is Home.

**Screens.**

- *Home* - counts of sessions needing input, running and idle (by display state, so a session on an offline machine counts as "state unknown"), a line per machine, and a fixed button grid: Needs input, Running, All sessions, History, New session, Machines, Settings, Refresh, and Schedules (n), the count of enabled schedules, on its own row (plain Schedules when core could not list them). A zero count still shows "(0)".
- *Sessions list* - the filters Input, Running, Idle, Active, Ended (its footer has an Archived list), a row of machines to narrow it, pages of eight; a row opens the session card.
- *Session card* - state, machine, account, model, folder, last report, and for a worktree session its branch, or "Worktree kept - has changes" / "Worktree kept" / "Worktree removed". Buttons follow the state: Type and Stop on a live session, the answer buttons of an open dialog, Reply for an `ask`, Resume and Resume with message on an ended one (an external or `tether run` session without a model of its own asks for one first), Archive or Unarchive on an ended one, Schedule on a platform or `tether run` one, Open in panel, Refresh, Back, Machine, Home. Stop asks first; a session started outside the platform is read-only.
- *Schedules* - see Schedules above.
- *Machines* - the list and a card per machine: agent and cswap versions, accounts with Switch buttons (each asks before switching), its sessions, and, when it has a watchdog, Restart, Stop, Start (each asks first) and Update (asks for the tag). A second Restart pressed from the same card later posts again; a double tap of one Confirm posts once.
- *History* - the machine's recent conversations, read live from the Mac through the panel; Continue starts one as a new platform session (once per card), a conversation already running offers its card, one that ended offers Resume.
- *Settings* - quiet hours (off, 22-08, 23-07, 00-08; in the window every message arrives without sound) and a level per notification kind (including Scheduled runs and Scheduled run missed): normal, silent or off. Needs input, Failed and Machine not responding never go off. Core applies the settings when it claims a notification, so the screen always shows core's own state.

**Prompts.** Some buttons send a message asking for a reply (a force-reply): type into a session, resume with a message, the tag to update an agent to, and the first message of a new session. The prompt's first line is its whole state, so the reply is routed by reading it back; send the reply to that message. A reply to a session notice types into that session, and a reply to an ended session's message gets "cs-N has ended." with [Resume with this message]. A reply that is a single `/word` is typed only when the word is a built-in command of the panel's list; any other (a partial name, a skill) gets "Not sent - /hel is not a built-in command. Add a word after it to send a skill command" (the bot has no skill list). A lone token with a dot, such as `/notes.md`, is text and is typed. In the panel, while the command list is loading or failed, a lone unknown `/word` says "The command list is still loading - try again in a moment". `/model` and `/effort`, with words or not, are never typed: "Change the model with the model chip in the panel - it restarts the session safely".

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

**At the Mac.** With the Mac app, most of what follows is a button: the menu's banner names the problem with its fix, and Settings > Diagnostics runs the `tether doctor` checks with a fix button per failure (Run Again checks again), shows the logs and has Copy Diagnostics (versions, `tether status`, `tether doctor`, `tether tools` and the last log lines, account emails left out, shown before it is copied). Without the app, in Terminal:

| Command | What | In the app |
|---|---|---|
| `tether status` | the agent's job and process, the server and panel link, the watchdog, power | the menu, Settings > Agent and Connection |
| `tether doctor` | every check, with the fix for each failure | Settings > Diagnostics |
| `tether ctl start` | enable and start the agent; also clears the crash-loop fuse | Start Agent, Clear and Start |
| `tether ctl stop` | disable and stop the agent until the next Start | Stop Agent |
| `tether ctl restart` | restart the agent (clears the fuse; refused when the job is not loaded) | Restart Agent |
| `tether ctl update <tag>` | install the release tag and restart the agent | Update Agent |
| `tether install --watchdog` | rewrite the hooks, the fast hook and the LaunchAgents | Settings > Agent > Repair install > Repair; Repair Install in Diagnostics |

`tether ctl start|stop|restart` run launchctl on this Mac only, so they work with the network down and without the watchdog (`tether ctl update` needs the network to fetch the release). `tether status`, `tether doctor` and `tether ctl` also answer in JSON with `--json`. "Another tether action is running: <action> since <time>" (exit 4) means another `tether ctl` or `tether install` holds the agent, from the app, the watchdog or a Terminal: wait until it finishes, then run yours again.

**Machine offline.** The panel calls a machine offline when its last heartbeat is older than 60 s. On the Mac, `tether doctor` (or the Mac app's menu) says which step fails; by hand:

```bash
launchctl print gui/$(id -u)/com.murygin.workflow-murygin.agent
ls -l ~/.local/state/workflow-murygin/agent.alive
tail -n 50 ~/.local/state/workflow-murygin/agent.log
```

If the job is not loaded, run `tether install` (or Start from the Watchdog section, or Repair install in the app). If the alive file is older than a minute while the job is loaded, the agent is stuck: Restart from the panel or the app, or `tether ctl restart` (`launchctl kickstart -k gui/$(id -u)/com.murygin.workflow-murygin.agent` on an agent before 0.5.0). If `agent.crashloop` exists, read it (the app shows its first line), fix the cause, then Start (the app's Clear and Start). A Mac that is asleep, shut down or showing the FileVault login screen runs no LaunchAgent (they are per-user, in the GUI domain): log in once after a reboot of an unattended Mac. Silence never marks a session failed; its state is shown as unknown while the machine is offline.

**"The machine did not answer in 15 s" or HTTP 504 "machine unreachable" on a folder browse.** The request reached core but the agent did not pick it up in time: the machine is asleep, offline or its agent is stuck. Check as above, then try again. The same 504 on the History tab reads "Machine did not answer - try again"; 503 reads "Machine offline".

**"Panel is typing - not sent" (Telegram).** A reply was not typed into the session because the panel's terminal holds the writer claim (someone is typing there). Finish or release it in the panel, or wait for the claim to lapse after 60 s idle, then reply again.

**A folder the agent cannot read.** macOS protects Desktop, Documents, Downloads, iCloud Drive and external disks (`tether doctor`: "No root is in a protected folder"). A first read there either asks on the Mac's screen, and the agent waits until someone answers, or fails at once with "Operation not permitted" for a location only Full Disk Access opens. Prefer roots outside them, such as `~/Development`. When one is needed, answer the prompt at the Mac, or look in System Settings > Privacy & Security > Files and Folders (and Full Disk Access) for the entry macOS made for the agent and turn it on.

**The Mac app shows no icon.** Open it again from Applications or Spotlight: it opens Settings at General (see The way back under Mac app).

**A chat that stops updating.** Reload the page: the session page re-attaches and replays what it missed. If the Mac was offline, the chat catches up when it returns.

**Telegram says "not sent" with another reason.** "<machine> is offline - not sent" and "Panel unreachable - not sent" are what they say; check the machine as above or the panel app in Coolify.
