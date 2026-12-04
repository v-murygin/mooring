# Troubleshooting

Start with the symptom. For the install steps, see [install.md](install.md); for the app, see [mac-app.md](mac-app.md).

**At the Mac.** With the Mac app, most of what follows is a button: the menu's banner names the problem with its fix, and Settings > Diagnostics runs the `tether doctor` checks with a fix button per failure (Run Again checks again), shows the logs and has Copy Diagnostics (versions, `tether status`, `tether doctor`, `tether tools` and the last log lines, account emails left out, shown before it is copied). Without the app, in Terminal:

| Command | What | In the app |
|---|---|---|
| `tether status` | the agent's job and process, the server and panel link, the watchdog, power | the menu, Settings > Agent and Connection |
| `tether doctor` | every check, with the fix for each failure | Settings > Diagnostics |
| `tether ctl start` | enable and start the agent; also clears the crash-loop fuse | Start Agent, Clear and Start |
| `tether ctl stop` | disable and stop the agent until the next Start | Stop Agent |
| `tether ctl restart` | restart the agent (clears the fuse; refused when the job is not loaded) | Restart Agent |
| `tether ctl update <tag>` | install the release tag and restart the agent (a uv install only) | Update Agent |
| `tether install --watchdog` | rewrite the hooks, the fast hook and the LaunchAgents | Settings > Agent > Repair install > Repair; Repair Install in Diagnostics |

`tether ctl start|stop|restart` run launchctl on this Mac only, so they work with the network down and without the watchdog (`tether ctl update` needs the network to fetch the release). `tether status`, `tether doctor` and `tether ctl` also answer in JSON with `--json`. "Another tether action is running: <action> since <time>" (exit 4) means another `tether ctl` or `tether install` holds the agent, from the app, the watchdog or a Terminal: wait until it finishes, then run yours again.

**Machine asleep.** A MacBook with its lid closed sleeps unless Remote access is on (Settings > Power in the Tether app); Power Nap wakes it for a minute now and then and it sleeps again. The panel and the bot show it asleep, nothing starts on it, and no offline notice is sent. Open the lid, or turn that setting on, to start work on it remotely.

**Machine offline.** The panel calls a machine offline when its last heartbeat is older than 60 s. On the Mac, `tether doctor` (or the Mac app's menu) says which step fails; by hand:

```bash
launchctl print gui/$(id -u)/com.murygin.workflow-murygin.agent
ls -l ~/.local/state/workflow-murygin/agent.alive
tail -n 50 ~/.local/state/workflow-murygin/agent.log
```

If the job is not loaded, run `tether install` (or Start from the Watchdog section, or Repair install in the app). If the alive file is older than a minute while the job is loaded, the agent is stuck: Restart from the panel or the app, or `tether ctl restart`. If `agent.crashloop` exists, read it (the app shows its first line), fix the cause, then Start (the app's Clear and Start). A Mac that is asleep, shut down or showing the FileVault login screen runs no LaunchAgent (they are per-user, in the GUI domain): log in once after a reboot of an unattended Mac. Silence never marks a session failed; its state is shown as unknown while the machine is offline.

**"The machine did not answer in 15 s" or HTTP 504 "machine unreachable" on a folder browse.** The request reached core but the agent did not pick it up in time: the machine is asleep, offline or its agent is stuck. Check as above, then try again. The same 504 on the History tab reads "Machine did not answer - try again"; 503 reads "Machine offline".

**"Panel is typing - not sent" (Telegram).** A reply was not typed into the session because the panel's terminal holds the writer claim (someone is typing there). Finish or release it in the panel, or wait for the claim to lapse after 60 s idle, then reply again.

**A folder the agent cannot read.** macOS protects Desktop, Documents, Downloads, iCloud Drive and external disks (`tether doctor`: "No root is in a protected folder"). A first read there either asks on the Mac's screen, and the agent waits until someone answers, or fails at once with "Operation not permitted" for a location only Full Disk Access opens. Prefer roots outside them, such as `~/Development`. When one is needed, answer the prompt at the Mac, or look in System Settings > Privacy & Security > Files and Folders (and Full Disk Access) for the entry macOS made for the agent and turn it on.

**The Mac app shows no icon.** Open it again from Applications or Spotlight: it opens Settings at General (see The way back in [The Mac app](mac-app.md)).

**"Could not load this screen."** The panel loads the schedule screens as separate files, and the browser could not fetch one: the tab was opened before a panel deploy, or the Cloudflare Access login expired. Press Reload; after a new Access login, reload once more.

**Every message to a session is refused with "a dialog is open", and no dialog is on screen.** The agent types into a session, and presses Shift+Tab for the mode chip, only after the session's first Claude Code hook. A session whose hooks never fire stays refused: hooks turned off with `disableAllHooks` in its settings, or missing from the config directory of the cswap account it runs on. After 20 s such a session waits at startup, and Telegram lists it as "waiting at startup". Its terminal view still types. Check that its settings leave hooks on and that the Hooks check of `tether doctor` passes; `tether install` rewrites the hooks.

**A chat that stops updating.** Reload the page: the session page re-attaches and replays what it missed. If the Mac was offline, the chat catches up when it returns.

**Telegram says "not sent" with another reason.** "<machine> is offline - not sent" and "Panel unreachable - not sent" are what they say; check the machine as above or the panel app in Coolify.

The panel shows the offline checks in the same words; see [Offline machine help](panel.md#offline-machine-help).
