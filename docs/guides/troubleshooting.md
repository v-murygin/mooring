# Troubleshooting

Start with the symptom. For the install steps, see [install.md](install.md); for the app, see [mac-app.md](mac-app.md).

**At the Mac.** With the Mac app, most of what follows is a button: the menu's banner names the problem with its fix, and Settings > Diagnostics runs the `mooring doctor` checks with a fix button per failure (Run Again checks again), shows the logs and has Copy Diagnostics (versions, `mooring status`, `mooring doctor`, `mooring tools` and the last log lines, account emails left out, shown before it is copied). Without the app, in Terminal:

| Command | What | In the app |
|---|---|---|
| `mooring status` | the agent's job and process, the server and panel link, the watchdog, power | the menu, Settings > Service and Connection |
| `mooring doctor` | every check, with the fix for each failure | Settings > Diagnostics |
| `mooring ctl start` | enable and start the agent; also clears the crash-loop fuse | Start Agent, Clear and Start |
| `mooring ctl stop` | disable and stop the agent until the next Start | Stop Agent |
| `mooring ctl restart` | restart the agent (clears the fuse; refused when the job is not loaded) | Restart Agent |
| `mooring ctl update <tag>` | install the release tag and restart the agent (a uv install only) | Update Agent |
| `mooring install --watchdog` | rewrite the hooks, the fast hook and the LaunchAgents | Settings > Service > Repair install > Repair; Repair Install in Diagnostics |

`mooring ctl start|stop|restart` run launchctl on this Mac only, so they work with the network down and without the watchdog (`mooring ctl update` needs the network to fetch the release). `mooring status`, `mooring doctor` and `mooring ctl` also answer in JSON with `--json`. "Another mooring action is running: <action> since <time>" (exit 4) means another `mooring ctl` or `mooring install` holds the agent, from the app, the watchdog or a Terminal: wait until it finishes, then run yours again.

**Machine asleep.** A MacBook with its lid closed sleeps unless Remote access is on (Settings > Power in the Mooring app); Power Nap wakes it for a minute now and then and it sleeps again. The panel and the bot show it asleep, nothing starts on it, and no offline notice is sent. Open the lid, or turn that setting on, to start work on it remotely.

**Machine offline.** The panel calls a machine offline when its last heartbeat is older than 60 s. On the Mac, `mooring doctor` (or the Mac app's menu) says which step fails; by hand:

```bash
launchctl print gui/$(id -u)/com.murygin.workflow-murygin.agent
ls -l ~/.local/state/workflow-murygin/agent.alive
tail -n 50 ~/.local/state/workflow-murygin/agent.log
```

If the job is not loaded, run `mooring install` (or Start from the Watchdog section, or Repair install in the app). If the alive file is older than a minute while the job is loaded, the agent is stuck: Restart from the panel or the app, or `mooring ctl restart`. If `agent.crashloop` exists, read it (the app shows its first line), fix the cause, then Start (the app's Clear and Start). A Mac that is asleep, shut down or showing the FileVault login screen runs no LaunchAgent (they are per-user, in the GUI domain): log in once after a reboot of an unattended Mac. Silence never marks a session failed; its state is shown as unknown while the machine is offline.

**"config.toml: unknown key models; known: roots, forbidden_modes, machine_shell, claude_api_key, codex_homes, disabled_agents, custom_agents, keep_awake".** The agent refuses to start on a key `~/.config/workflow-murygin/config.toml` does not know, and says so in `~/.local/state/workflow-murygin/agent.log`; after a few tries the crash-loop fuse stops it. The models come from the agents themselves and `models` is not a setting: delete that key (any other unknown key the same way), then `mooring ctl start`.

**"The machine did not answer in 15 s" or HTTP 504 "machine unreachable" on a folder browse.** The request reached core but the agent did not pick it up in time: the machine is asleep, offline or its agent is stuck. Check as above, then try again. The same 504 on the History tab reads "Machine did not answer - try again"; 503 reads "Machine offline".

**"cs-N is busy - not sent" (Telegram) or "busy" under the panel's box.** The session's agent has not answered the Mac's agent's start yet, or the Mac's agent is reconnecting to the session. Wait a moment, then send again. A prompt sent during a turn is not refused: Claude and the ACP agents read it when the turn ends, and Codex takes it into the running turn. "That request is no longer open - not sent" means the question or permission was answered elsewhere or withdrawn. "cs-N did not get that - <Agent> stopped - not sent" (the panel says "Not sent - <Agent> stopped before it got it") means a message did not reach the session's agent because it exited or its pane went first; resume the session and send it again. "Change the model with the model chip in the panel - it changes a running session's model at once" (the panel says "Use the model chip - it changes this session's model, not the Mac's default") is the refusal of a message that opens with `/model` or `/effort`.

**A folder the agent cannot read.** macOS protects Desktop, Documents, Downloads, iCloud Drive and external disks (`mooring doctor`: "No root is in a protected folder"). A first read there either asks on the Mac's screen, and the agent waits until someone answers, or fails at once with "Operation not permitted" for a location only Full Disk Access opens. Prefer roots outside them, such as `~/Development`. When one is needed, answer the prompt at the Mac, or look in System Settings > Privacy & Security > Files and Folders (and Full Disk Access) for the entry macOS made for the agent and turn it on.

**The Mac app shows no icon.** Open it again from Applications or Spotlight: it opens Settings at General (see The way back in [The Mac app](mac-app.md)).

**"Could not load this screen."** The panel loads the schedule screens as separate files, and the browser could not fetch one: the tab was opened before a panel deploy, or the Cloudflare Access login expired. Press Reload; after a new Access login, reload once more.

**A session says "Waiting to start" or "The agent did not start".** The session's agent (Claude, Codex, Hermes, agy or OpenCode) did not answer the Mac's agent within 30 s of a start or resume, most often because it is not signed in on that Mac, or for Claude on the cswap account it runs on. Sign it in there (for Claude, run `claude` once in a terminal; for the others see below), check `mooring doctor`, then Stop the session and start it again; Stop clears the marker.

**An agent not signed in.** `mooring doctor` warns "<Agent> is signed in: Not signed in", or "Every Codex folder is signed in: Not signed in: Codex 2 (<folder>)". Its Sign In opens Terminal on `mooring accounts signin <agent> <id>`; without the app, run that command in a terminal on the Mac. For Claude, type `/login` in the Claude Code it opens; for Codex it runs `codex login` in that folder; Hermes, agy and OpenCode run their own sign-in. The check reads what the agent last asked the agent CLI, so it clears within a few minutes of the sign-in.

**An agent below its minimum version.** "<Agent> is new enough: 0.23.1 is older than 0.23.4": Mooring offers that agent no models until it is updated. Use Update on the agent's page in Settings > Agents, or the agent's own update command, then wait for the next catalog check or restart the agent.

**Hermes, agy or OpenCode shows as not signed in, or offers no models.** The Mac's catalog asks each ACP agent for its models with an empty `session/new`; an agent that answers `auth_required` is signed out and offers no models. Each agent keeps its own provider login in its own config, so sign it in once in the machine shell or a terminal on the Mac: `hermes model`, `agy acp --login` (or `agy`), `opencode auth login`. Mooring.app's Sign In runs the same through `mooring accounts signin <agent> 1`. A signed-out agent is checked again every 5 minutes, so it shows within that time; an API key in the shell does not sign it in, since Mooring strips `ANTHROPIC_API_KEY`, `OPENAI_API_KEY` and `CODEX_API_KEY` from every ACP process.

**An old agy without `acp`.** agy speaks ACP from 1.5.0 on (`agy acp`); an older one has no such subcommand. `mooring doctor` warns "agy is new enough: <version> is older than 1.5.0", and Mooring does not start it: agy offers no models in New session. Update agy with Update on its page in Settings > Agents or `agy update`, then wait for the next catalog check or restart the agent.

**A Codex folder that is not a folder.** "Every Codex folder is readable: Not a readable folder: <path>" is an error: a Codex session on that account cannot start, because Codex refuses a `CODEX_HOME` that does not exist. Create the folder with `mkdir`, or remove it from `codex_homes` (Codex's page in Settings > Agents, or `mooring config set codex_homes`), then sign it in.

**Codex is greyed out in New session, or a Codex turn fails at once with a sign-in error.** The Codex account folder the session runs in is not signed in. The picker disables Codex when the Mac's first `codex_homes` folder is signed out ("Codex: Sign in on <Mac> first"); the machine page shows each Codex account with its sign-in state, read every 5 minutes. In the machine shell, sign the folder in with `CODEX_HOME=<folder> codex login` (create a new folder with `mkdir` first: Codex refuses one that does not exist), then wait for the next read or restart the agent. Mooring strips `OPENAI_API_KEY` and `CODEX_API_KEY` from every Codex process, so an API key in the shell does not sign a folder in.

**A Codex turn fails with "model is not supported".** The account the session runs on may not use the session's model, and the turn ends failed with the failed notice. Resume the session on a model the Mac's Codex lists in New session (the list is Codex's own `model/list` for the first account), or on an account that has the model.

**Continue in panel or Continue on the Mac is missing, or refused.** Continue in panel is offered only for a Claude session started by hand, and only while it is idle with no dialog open: in a turn it says "Once this turn ends", with a dialog open "A dialog is open in the terminal on <Mac>", and a prompt typed in the terminal in the moment between the check and the stop is lost with its turn. If the Mac cannot stop that process the session stays as it was and the notice "Not continued in panel" says so. Continue on the Mac is offered for a live platform session whose agent can reopen a conversation in a terminal and that is not stopping; core refuses one still starting, one waiting at the startup marker ("The agent has not started in this session - stop it instead") and one already pending ("It continues on <Mac> once this turn ends"). The notice "Not continued on the Mac" means the stop never ran.

**`mooring continue <id>` waits or stops with a reason.** It waits while the session finishes its turn ("Waiting for session <n> to finish its turn"); Ctrl-C stops the wait and leaves the handoff asked for, so run the command again later. "Session <n> was not stopped and still runs in the panel" means the handoff was cancelled, for example by a Stop; "Session <n> ended on this Mac; the command to continue it is shown in the panel" means the record never appeared and the panel's "Continued on" dock holds the command. "The folder of session <n> is gone" means the session's folder was removed; "Session <n> runs on Codex account <k>, and config.toml lists <m> codex_homes" means the folder list changed since. A Hermes, agy or OpenCode session opens with that agent's own command, which must be installed on the Mac.

**A chat that stops updating.** Reload the page: the session page re-attaches and replays what it missed. If the Mac was offline, the chat catches up when it returns.

**Telegram says "not sent" with another reason.** "<machine> is offline - not sent" and "Mooring's panel is unreachable - not sent" are what they say; check the machine as above or the panel app in Coolify. "cs-N did not accept that - not sent" means the Mac is up and its agent refused the answer or the text (it was not one of the request's options, or it was too long); the bot does not send it again. Press the buttons once more, or open the session and answer in the panel.

The panel shows the offline checks in the same words; see [Offline machine help](panel.md#offline-machine-help).
