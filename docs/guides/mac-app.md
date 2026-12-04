# The Mac app

Tether for Mac (`mac/`) is a menu bar app for the Mac it runs on. It is a controller for the agent, not a second agent. For the install and pairing steps without the app, see [install.md](install.md); for a problem, see [troubleshooting.md](troubleshooting.md).

It shows whether this Mac's agent runs and reaches the server, starts, stops and restarts it (also with the network down), keeps the Mac awake while sessions run (and, on a laptop, can keep it reachable with the lid closed), switches the active cswap account, renames the Mac, connects it to the server without a code, updates itself, checks, installs and updates the agent's tools, and puts the manual steps of this page behind buttons. It reads only the agent's files `status.json` and `watchdog.json` and runs `tether` subcommands with `--json`: it talks to the server only through `tether` (never itself), never opens `credentials.json` and holds no secret. The only privileged step is the one-time permission for remote access (see Remote access with the lid closed below). It needs agent 0.5.0 or later; with an older agent it says so and points to the panel's Watchdog section, where the update is done.

## What the app never does

- It never talks to the server itself: server calls go through `tether` (and release checks through `gh`). It never opens `credentials.json` and holds no token.
- It never runs sudo and has no privileged helper. The one administrator action is the lid setting, two literal `pmset` commands behind the system prompt.
- It never writes into the agent's state or config directories except through `tether`.
- It never becomes a dependency of the agent: the agent and the watchdog are LaunchAgents, so Quit or a crash of the app stops nothing.
- It needs no Full Disk Access, Accessibility or Apple Events permission.
- Pairing codes travel as one argument and are never stored or logged. Diagnostics carry no emails or tokens and are shown before they are copied.

**What quitting does.** Nothing to the agent. The agent and the watchdog are the LaunchAgents `tether install` loaded, and the app is never their parent (the launcher is): Quit ("The agent keeps running"), a crash or deleting the app leaves them running, and the panel and Telegram keep working. Only a confirmed Stop Agent stops the agent.

**Install.** Each release carries a notarized disk image and its checksum. The repo is private: download with an authenticated `gh` (or a browser signed in to GitHub). In Terminal:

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

**Login Items and the launcher.** The agent and the watchdog start through a small program inside the app, `Tether.app/Contents/MacOS/agent-launcher`, so System Settings > General > Login Items & Extensions lists them as one item named Tether under Allow in the Background, with the app's icon (the app itself is a second Tether row under Open at Login). On the first start macOS posts "App Background Activity" for Tether. Keep it on. Without the launcher (the app is not in Applications, or the launcher was turned off) macOS names a LaunchAgent after its program and lists two "tether" items.

- **Updating the choice.** The app offers it only when it sits directly in `/Applications` or `~/Applications` and its launcher passes the check below. Settings > Agent shows "Show the agent as Tether in Login Items" with Update Login Items..., "The agent starts through another copy of Tether" with Use This Copy..., or, once it is in use, "Starts through Tether" with Start Without Tether.... Each asks first and restarts the agent and the watchdog once; sessions keep running in tmux and the panel reconnects in a few seconds. The confirm's default button is the action, not Cancel. From a Terminal: `tether install --watchdog --launcher <path>` or `--no-launcher`.
- **The choice sticks.** `tether install --no-launcher` is remembered: later installs and Repair keep starting `tether` directly. `--launcher <path>` clears it again. The launcher must be signed with this developer's Developer ID and carry the Tether launcher identifier; `tether install` refuses one that does not verify and says why.
- **Before you delete Tether.** The plists name the launcher inside the app. Switch back first: Settings > Agent > Start Without Tether..., or `tether install --watchdog --no-launcher`. If the app is deleted or moved anyway, the watchdog notices after two passes, rewrites both plists to fall back (to `tether` directly, unless another installed Tether's launcher verifies) and restarts the agent; if the watchdog is not running, nothing starts until you run `tether install --watchdog` (over SSH too), which falls back the same way by itself. A cleaner app such as AppCleaner may offer to remove "related files" when an older copy of the app or Tether.app goes to the Trash: press Close. Its list includes `~/Library/LaunchAgents/com.murygin.workflow-murygin.agent.plist` and `.watchdog.plist`, and removing them stops the agent.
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

**Remote access with the lid closed.** Keep awake cannot stop a closed MacBook from sleeping: macOS forces that sleep, and everything stops (the agent, your sessions and their connection). Settings > Power > Remote access (laptops only) keeps the Mac awake with the lid closed, so you can walk away and start sessions from the panel or Telegram.

- **Remote access:** Off, While sessions run (plus 3 minutes after the last one ends) or Always. **Battery floor:** 10 to 50 % (20 by default); on battery under it the Mac may sleep again. The agent applies both within 5 seconds.
- **Allow Tether to Change Sleep...** is asked once: it explains what it adds, then macOS asks for administrator access, and the app writes `/etc/sudoers.d/tether` (checked with `visudo -c`), which lets this account run exactly `/usr/bin/pmset -a disablesleep 0` and `/usr/bin/pmset -a disablesleep 1` without a password, and nothing else. **Remove Permission...** deletes the rule and lets the Mac sleep again.
- The agent holds the system `SleepDisabled` flag through that rule while the mode wants it, and lets the Mac sleep under the battery floor, after a thermal warning, when the mode no longer wants it and when it stops. A watchdog that finds the agent gone clears it too. It clears only a flag it set itself (a `lid.held` marker in the state folder), never one set by hand. When the lid closes it turns the display off (`pmset displaysleepnow`).
- **Now** (and a menu line while the mode is set) reads Available remotely - the lid can be closed, Waiting for a session, Paused - battery under N %, Paused - the Mac is running hot, Needs permission, or Off.
- A closed MacBook in a bag can run warm; the floor and the thermal pause are the guards. Without the app: `tether config set keep_awake.lid off|sessions|always` and `keep_awake.battery_floor 10|20|30|40|50`, with the rule above in place.

**Tools.** Settings > Tools lists what the agent uses (`tether tools`): Claude Code, tmux, uv and git (required), cswap and gh (optional), plus Claude Code's hooks and `tether` itself, each with its version, path, how it was installed and its actions. Install and Update first show the vendor's exact command and run it as you, without administrator rights; the output streams into a sheet with Stop and never leaves the Mac. One action runs at a time. Homebrew, the Claude Code sign-in and the gh sign-in are only copy lines (Copy, Open Site). The tab checks for newer versions when it opens if the last check is older than 6 hours (Check Now does it at once; `tether tools latest`): a tool with a newer version says "Update available: 2.1.330 -> 2.1.341" and offers Update.... The confirm shows the vendor's exact command and also has Open in Terminal, which runs the same command in a Terminal window (same lock, same catalog) instead of in the sheet. git and Homebrew update with macOS and themselves. Without the app: `tether tools`, `tether tools run <tool> <action>`.

**Accounts.** Settings > Accounts shows each cswap account's used percent and reset time, with a Switch... button per inactive account; the menu's Accounts section does the same. The confirm says the switch changes the Claude account of every Claude Code session on this Mac, also the ones running now. It runs `tether accounts switch <number>`; the new checkmark appears within about 20 s. The toggle "Show accounts in the menu" hides the section in the menu only.

**Renaming the Mac.** Settings > Connection > Rename... (or Rename in the panel's machine header) sets the name the panel and Telegram show: `tether machine rename <name>`. It must be unique among machines. The menu follows within 15 s.

**Connect.** Settings > Connection > Connect... (also the setup card's Paired step) asks the server to add this Mac under a name, with no code to copy: `tether join --server <url> --name <name>`. The app shows an 8-character code; in the panel's Machines page the request appears as "New Mac ... wants to connect". Approve it only if it shows the same code, and deny anything you did not start. A request ends after 10 minutes; at most 3 can be open and 10 can be made an hour. After approval the Mac saves its token and the app installs or restarts the agent. If that is not possible, "Pair with a Code Instead..." is the code path above (`tether pair <code> --server <url>`). A Mac that is already paired shows Connect Again..., which warns that it becomes the machine you approve and the old entry stays in the panel until you remove it.

**Updating Tether.** Settings > General > About checks GitHub once a day while the app runs (and on Check for Updates) with `gh release view`; it needs the GitHub CLI installed (Tools) and signed in (`gh auth login` in Terminal). An automatic check that fails stays silent; a manual one shows the reason. Update to <version> downloads the disk image and its checksum, checks the checksum, `spctl` and the app's signature and bundle id, stages the new app next to the old one, checks it again and swaps it in one step; then "Tether <version> is ready" offers Relaunch or Later (the swap finishes at the next quit). The agent keeps running throughout. After the swap these stay as they were: the app's settings, Open at login, notification permission, folder and Full Disk Access grants and the Login Items row; macOS posts no new notice. A download that is not notarized or not signed by Tether's developer is refused and nothing is changed.

**Pairing link.** After Machines > Add machine shows the code, a desktop Mac browser also offers "Open in Tether". It opens Settings > Connection with the Pair sheet filled in ("Pair this Mac with agents.murygin.app?"); nothing pairs until you click Pair. Only a link to `https://agents.murygin.app` with an 8-character pairing code is accepted; anything else is refused with its reason and fills nothing. On a Mac that is already paired the app first warns that the new code pairs it as the machine you just created (the old entry stays in the panel until you remove it there). By hand: Settings > Connection > Pair (`tether pair <code> --server <url>`); the app then restarts the agent or installs the LaunchAgents.

## Remove the app

Switch the agent back first (see Before you delete Tether above), quit the app and move it to the Trash. The agent, the watchdog and your sessions keep running.
