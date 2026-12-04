# The panel

The panel is the web app for your sessions, machines and schedules. This page covers what you do in it. For the Telegram bot, see [telegram.md](telegram.md); to add a Mac, see [install.md](install.md).

## Sessions from a terminal

- Attach to a platform session in a terminal: `tmux -L wm attach -t cs-<id>` (the id is the session id the panel shows). Detach with the tmux prefix and `d`; do not exit the pane.
- `tether run [claude arguments]` - start claude through the agent so it is tracked as a platform session of this Mac and attached in your terminal. When the agent is not running or the Mac is not paired it starts the real `claude` directly and says so. With `--alias` the plain `claude` command does this. Every argument goes to claude, except a first `-h` or `--help`: that prints `tether run`'s own usage and starts nothing (so with the alias, `claude --help` does too; `command claude --help` is claude's own help).
- `tether ask <text>` - from inside a session, ask the owner a question: it arrives as a needs-input message (up to 4000 characters).
- `tether report --status done|failed --summary-file <file> [--attach <json file>...]` - from inside a session, file the session's one report (summary and JSON attachments; each file up to 64 KB, the whole report under 800 KB).
- `tether meta key=value...` - from inside a session, attach short labels to it (keys `[a-z][a-z0-9_]{0,31}`, values up to 200 characters).

`tether ask`, `tether report` and `tether meta` find their session by walking up to the nearest claude process and fail with a message when run outside one. Each one, and `tether` itself, prints its usage for `-h` or `--help` and does nothing else.
## Chat and History

A session's page has a Chat tab and, for live sessions started through the platform or `tether run`, a Terminal tab and the controls; an ended session shows Chat only. On a phone the Chat tab opens first; the last tab chosen is remembered in the browser. A session started outside the platform (plain `claude` without `tether run`) is read-only: Chat only, no controls; use `tether run` or Resume in platform to type into it.

The chat shows "Loading conversation" until the Mac has sent the transcript, and "No conversation yet" only when it is really empty. A tool row shows how long the call took (from a second up), and a running one counts its seconds while the session is running; the time includes any wait for your permission answer. A Task or Agent row shows its subagent's last three steps with their status and "+N more steps"; "Show full run" opens the whole run in a side sheet (a bottom sheet on a phone). A teammate's run sits under the Agent row that started it, as any subagent's does. Subagent runs whose call is not in the part of the transcript the chat loaded are one row at the top, "N subagent runs not linked to a call"; open it to list them and pick one to read. Opening or closing a row in a chat longer than the screen stops the chat following new messages, so the row stays where it is; "Jump to latest" follows again. "Collapse all", beside Debug, closes every open row.

Each machine card has a History tab: the machine's recent conversations (title, folder, last activity), read live from the Mac and never stored on the server. Continue opens the New session form with the machine and folder fixed and the conversation to resume.

## The session page: composer, chips and live facts

These need an agent of 0.4.0 or later on the session's Mac (see [Version gate](#version-gate)) and a live platform or `tether run` session; an external session shows only what the transcript carries (the gauge and the todo bar).

- **Mode chip** (writer only). Picking a mode sends Shift+Tab presses to the pane (at most six) and shows the mode read back off the screen; this browser tab keeps that answer for the session, also when you leave the session and come back, until a newer prompt or a restart. Right after a resume or a model restart the chip shows the mode the session was resumed in, until the next prompt records the mode again. Picking the mode the chip already shows asks the Mac too, and the chip takes its answer: use it when the chip may be stale, after a reload or a switch on another device. It says why when it cannot: the mode is not in this session's cycle (it was started without it), a dialog is open, the screen could not be read, an earlier switch is still running, or the Mac did not confirm. A mode the Mac's `forbidden_modes` config lists is never reachable from the panel.
- **Model and effort chip.** The platform never types `/model` or `/effort`: Claude Code would save either as the Mac's own default. A pick asks first and then restarts the session: stop, wait for it to end, resume the same conversation with the new model or effort. Offered only while the session is idle or waiting for you, so no turn is cut. Its progress and outcome show under the session header; a refused resume shows core's words. Until a reply on the new model arrives the chip says "next reply".
- **Context gauge.** A ring with the percentage of the context window used, an estimate from the last reply's token counts in the transcript: muted below 70 %, warning from 70 %, bad from 90 %. On a phone-width screen it shows only from 70 %. Hidden until there is a reply, and after a compaction until the next one. The window is 1,000,000 tokens for the current models and for a model id ending `[1m]`, otherwise 200,000.
- **Todo bar.** Above the composer while the agent's todo list has open items: "3 of 7" and the item in progress; tap for the whole list.
- **`/` and `@` autocomplete.** `/` at the start of the box lists built-in commands plus the Mac's commands and skills (user, project and enabled plugins; names and one-line descriptions only, never file bodies); `@` lists files under the session's folder (in a git work tree the tracked and untracked files that are not ignored, else a walk to depth 8 that skips `.git`, `node_modules`, `.venv`, `dist` and `build`). A built-in that opens a menu in the terminal says so. The lists read the Mac live and show "Mac offline" or "No answer from the Mac" when it cannot. A message that is a single `/word` is sent only when the word is a command's exact name: Claude Code would run its menu's top entry for a partial one (`/hel` ran `/help`). Send or Cmd+Enter with the list open puts the highlighted command in the box instead, and without one the note says "Pick a command from the list - /hel is not one". `/model` and `/effort` are never sent, with words after them or not: typed, they would save the Mac's default model or effort; the note says "Change the model with the model chip - it restarts the session safely".
- **Drafts.** Text typed and not sent stays in this browser for 30 days, per session; a list row with a draft shows a pen mark. Nothing is sent to core.
- **Unread.** A blue dot on a session row that went idle or ended since you last looked; opening it marks it read, and the Filters popover has "Mark all read". Per browser.
- **Copy.** A message, a command and a code block each have a Copy key: on hover or focus with a mouse, a half-second press on a phone.
- **Fork from here.** Each of your prompt bubbles in the chat has a Fork key beside its Copy key, shown the same way; a slash command, drawn as a divider, has none. It opens the Fork dialog as "Fork cs-<id> from this message": the new session continues a copy of the conversation that ends with that prompt and its answer, without the later turns, and the original is not changed. Only the prompt's id goes to core, never its text. The key is on the prompts of the session's current conversation only, not on Claude Code's own lines (a task notification, a command's or a `!` shell's output, an interruption) or a subagent's. It needs agent 0.8.0 on the Mac, and the panel hides it for an older agent (see [Version gate](#version-gate)); a message the Mac's transcript does not hold fails the start with "message not found in this conversation".
- **Mermaid.** An assistant ` ```mermaid ` block is drawn as a diagram (sanitized, no scripts or links) with "Show source"; over 20,000 characters or a diagram Mermaid cannot draw stays a code block with a note.
- **Questions with several steps.** A question dialog with more than one question, or with a multi-select question, is answered in the card above the controls, one question at a time like Claude's own dialog: radio rows for a single-select question, tick boxes for a multi-select one, and an "Other" row with a one-line text box (at most 1000 characters). Next stays off until the question has an answer; the last one leads to a review of every question and its answer, with Submit and Back. Submitting types the answers through the same keyboard claim and checks as the answer buttons, and a send the Mac did not confirm reopens the question. A single single-select question, a permission and a form keep their buttons.
- **Command palette and shortcuts** (a mouse or keyboard, not a phone). Cmd+K (Ctrl+K elsewhere) searches sessions and actions; `N` new session, `/` search the list, Alt+Up and Alt+Down the previous and next session, `?` lists them. They are ignored while you type in a field or the terminal, except Cmd+K.

## Attachments

The paperclip in the composer, a pasted image or a file dropped on it sends files from the phone or browser to the session's Mac; the agent's absolute path to each lands in the message box, and Claude reads it with its Read tool.

- Allowed: images (PNG, JPEG, GIF, WebP) and `.pdf .txt .md .log .json .csv .yaml .yml .diff .patch`. At most 10 files per message; an image is at most 5 MB after the browser shrinks it (long edge over 2000 px becomes 2000 px, re-encoded as JPEG at 0.85, a PNG with transparency kept as PNG while it fits); any other file at most 10 MB; the panel refuses a request over 20 MB. An iPhone HEIC the browser cannot read is refused ("pick Most Compatible or a screenshot").
- Writer only, a live platform or `tether run` session, agent 0.4.0 or later. The chip says "Mac offline", "Too large", "Not this kind of file" or "Upload failed - try again" (with Retry).
- The bytes go panel to agent in chunks and are never stored by core or Postgres and never logged. They land in `~/.local/state/workflow-murygin/attachments/cs-<id>/` (folder 0700, files 0600, named `<8 hex>-<sanitized name>`), only for a session this agent runs. The folder is at most 100 MB per session.
- Every start, resume and fork grants that folder with `--settings '{"permissions":{"additionalDirectories":[...]}}'`, so Claude reads an attachment without a permission prompt and the start asks nothing. A session started before 0.4.0, or a `tether run` session whose own arguments carry `--settings`, lacks the grant: its first Read of an attachment asks, and shows as needs input.
- The agent deletes files older than 7 days, and the empty folders of sessions it no longer runs, every hour; a folder nothing was uploaded to goes as soon as its session's pane is closed. An upload idle for 60 s, or open when the channel reconnects, is deleted.

## Changes

A third tab, Chat | Terminal | Changes (Chat | Changes for an ended or external session), shows what the session changed in its folder's git repository: the repo and branch, "4 files, +120 -33", and one row per file with its status letter, path and counts; tap a row for its diff. It loads when opened and refreshes when the session goes idle or ends, and every 30 s while it runs. Session info carries the same summary.

- Read live from the Mac by the agent (`git status`, `git diff --numstat`; at most 500 files; an untracked file's lines are counted over its first 1 MB). A diff is cut at 512 KB ("Diff cut at 512 KB - open it in the terminal"). Every git call is read-only, never takes the index lock a running session may need (`GIT_OPTIONAL_LOCKS=0`) and times out after 10 s.
- The diff text is file content: it travels panel to browser only, never to core, and is never logged.
- States: "Not a git repository", "No changes", "Mac offline", "No answer from the Mac - Refresh".

## Pull requests

A session whose branch has a pull request shows its number on the session row, coloured by its status: red for CI failing or a conflict, amber for changes requested, green for approved or merged, no colour for the rest. Session info has a Pull request row with the number and the status in words. Both open the pull request on GitHub in a new tab. The Mac reads it with its own `gh` every 2 minutes; how, and the notices it sends, are in [sessions.md](../sessions.md#pull-requests).

## Worktrees and their removal

"New worktree" (New session, Fork, Duplicate and schedules) starts the session in its own git worktree so parallel agents in one repository do not collide: a new branch `wm/cs-<id>` made from the repository's last commit (uncommitted changes are not in it), checked out at `<repo>/.claude/worktrees/cs-<id>`. The same subfolder as the chosen folder is used inside it. The agent adds `/.claude/worktrees/` to the repository's `info/exclude`, so the main tree's status stays clean. A folder that is not in a git repository, or a repository with no commit, is refused. Session info shows "Worktree - wm/cs-<id>", its path and a Copy key.

**Automatic removal.** A worktree must not pile up. 24 hours after its session ended, core asks the Mac to remove it (a Mac that is offline or does not answer is asked again hourly). The agent removes it only when all of these hold: no uncommitted changes, its branch has no commits beyond the commit it was made from, no other session is working in it, and it holds no ignored file a tool cannot make again. A `.env` or notes are such files; `node_modules`, `.venv`, `venv`, `dist`, `build`, `__pycache__`, tool caches, `.next`, `target` and `.DS_Store` are not. Otherwise the worktree is kept, not asked about again (until the session is resumed and ends again), and Session info and the Telegram session card flag it "has changes" (Telegram: "Worktree kept - has changes"). The branch is always kept. A scheduled run's worktree follows the same rule, so a schedule with a worktree does not fill the disk. The cleanup sends no notice.

**Manual removal.** Session info > Remove worktree on an ended session (Confirm "Remove the worktree of cs-12?"): the folder goes, the branch stays, and git refuses while there are uncommitted changes. It never forces. Git still deletes ignored files, so the result says "Removed - deleted ignored files: .env, ..." when any went (and a refusal because of uncommitted changes also names the ignored files it would have deleted). Core refuses with "Another session works in this worktree" (409) while a live fork works in that folder (a fork keeps its source's folder). After removal Session info says "Worktree removed", and Resume is refused with "Its worktree was removed - Duplicate it instead". A fork that worked in that folder is refused on Resume, and a new Fork of either session is refused, with "Its worktree was removed - Duplicate cs-12 instead", naming the session the worktree was made for: its Duplicate makes a new worktree of the same repository. While the removal is queued or running, the same Resume and Fork get "Its worktree is being removed - try again in a minute".

## Archive

An ended session can be archived (a running one cannot: "A running session cannot be archived"): it leaves the Ended and All lists and the Telegram ended list, and the Archived view lists it. A resume brings it back. The panel offers Archive beside Resume on an ended session, in Session info and in the row menu; the Ended list has "Archive all ended" (asks with the count) and a final "Show archived (N)" row. Telegram: Archive and Unarchive on an ended session's card, and an Archived list reached from the Ended list. In a bot with topic mode on, archiving also deletes the session's Telegram topic and its messages, and "Archive all ended" does this for each session; unarchive or resume makes no topic until the next notice.

## Web push

The panel pushes the same notices Telegram gets, to a phone or computer that installed it, even when Telegram is muted. The text is end-to-end encrypted to the browser (Web Push, no third-party account); the push service sees only timing and size.

**What is pushed.** A notice whose kind is at the level `normal` in Telegram settings right now (a `silent` kind, a notice in the quiet hours and an `off` kind are not pushed: a push always makes a sound; out of the box that is only the kinds where you must act), that is not about a session you are watching, that was not suppressed and is under 10 minutes old, so a long outage or deploy never floods the phone. The notification shows the title and the text cut to 200 characters; a later one for the same session replaces the earlier. A tap opens or focuses the panel on that session (the Machines page for a machine notice).

**While you watch a session.** A session's own notices (needs input, failed, report, paused) are not pushed while its screen is open in a visible tab you used in the last 2 minutes, and Telegram delivers them without sound, so the chat still has them and their answer buttons. Hiding the tab, leaving the screen or 2 minutes without a click, pointer move, key, touch or mouse wheel ends it (a scroll alone does not count: the chat scrolls itself while it streams). Machine, watchdog, command and schedule notices are pushed as usual. If the panel stops reporting, core sends every notice as usual again within 45 s. *Quiet while I watch in the panel* in the bot's Settings turns this off.

**Setup, once.** Make the VAPID key pair on your Mac without printing it, set the panel's variables from the file (names in [deploy.md](../deploy.md)), and redeploy the panel:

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

- Normal: a session starts with the title "<name> - <local date and time>" unless the schedule has one, and a silent notice says "▶️ Started · <name>" (on <machine>). The session's own messages (needs input, failed, report) work as for any session.
- The machine is offline: the run waits (one waiting run per schedule; a further due becomes "skipped, still waiting for <machine>"). A start is never queued for a sleeping Mac, also not on a beat from a Power Nap or maintenance wake. When it wakes, the run starts after the first heartbeat, if that is inside the catch-up window ("Run when the Mac is back within", default 12 h, 0 to 48 h; 0 means a start is only taken within a minute of the due time). Past the window the run is "missed" and you get one "❌ Did not run · <name>" notice.
- The last run is still at work (starting, running, or waiting for your answer): the overlap setting decides. Skip (the default) records a skipped run and a silent notice; Wait holds a waiting run until that session goes idle at the prompt or ends (or the window passes); Run alongside starts anyway. A session idle at the prompt has finished its turn and never blocks the next run, so a daily schedule runs every day even when you leave its sessions open.
- Core was down across several dues: the earlier ones fold into one "N runs missed while core was down" run without notices; the latest due starts when it is inside the window, else it is missed with one notice.
- A start core refuses (a folder that is not allowed, a machine below 0.4.0 for a worktree) is a "failed" run and a notice. A machine that was removed fails the run and pauses the schedule. An agent that refuses the start ends the session as a failed start; the run stays "started" and shows that session's state.

**Changing a schedule.** Pause (`enabled: false`), a change of recurrence or time zone, and delete cancel a waiting run; no other edit does. A change of recurrence or time zone also restarts an interval's count and recomputes the next run. Resuming does not catch up the time spent paused. Delete hides the schedule and keeps its runs and sessions. "Run now" starts a run at once (the Mac must be online and awake; overlap is ignored; the next scheduled run is unchanged).

**Where.** Telegram: `/schedules` and the Schedules button on Home list them; a card shows the settings, the next run and the last five runs, with Pause or Resume, Run now and Delete (each of the last two confirms once) and Open in panel. A session's card has a Schedule button with four presets (every day 09:00, weekdays 09:00, Mondays 09:00, every hour) and a link to the panel for anything else; a preset needs a session that has a first prompt. Settings has a level for "Scheduled runs" (started and skipped, written silent) and "Scheduled run missed", neither of which is locked on.

The panel: Schedules in the sidebar footer, in Settings > System (the way in on a phone) and in the Cmd+K palette. The list shows each schedule's rule, machine and folder, its next run or Paused / Finished / Waiting to start, a lamp for the last run and an Enabled switch. Above it a filter picks All, On (a once waiting to start counts as on), Paused or Finished, and, when the schedules are on two or more machines, one machine; it filters the list already loaded and is kept in the URL (`?state=`, `?machine=`), so a reload, a shared link or the back link of a schedule opened from the list keeps it; a `?machine=` that names none of the listed machines is dropped. A schedule switched on or off stays in the list until the filter changes, even when it no longer matches. When the filter hides every schedule the list says "No schedules match" and Show all clears it. New schedule (`/schedules/new`) is the form with What, Where, How, When and "If it cannot run" groups and a live preview from the rule as you type it ("Next (New York time): ..."); Once starts on today's date when 09:00 on the schedule's clock is still ahead, else tomorrow's, and that default follows a change of the Time zone until you set a date yourself; its Account row offers "Keep the current account" (no switch: the run takes whatever account the Mac is on then) or a switch to one named account. Session info > "Repeat on a schedule" (a platform or `tether run` session with a first prompt) opens the form prefilled from that session: machine, folder (a worktree session's repository, with New worktree on; the same for a fork whose folder is in another session's worktree, removed or not), model, effort, mode, prompt and name (cut to 80 characters). A schedule's page (`/schedules/<id>`) has Run now, Pause or Resume and Delete (Run now and Delete confirm; a finished once has no Pause or Resume, and its list row has no switch, since core could only refuse it), its Runs (time, status, the session it started with that session's state, and why a run waited, was skipped or was missed) and the same form to edit it; Save sends only what you changed. Every time on these screens, and on the Telegram card, is on the schedule's own clock, whatever the browser's or the phone's zone is; a zone other than New York is named in the rule's words ("Every day at 09:00 (Berlin)").

## Offline machine help

When a Mac is asleep the help says that nothing starts or answers until it wakes, that sessions keep their state, and that Remote access in the Tether app (Settings > Power) keeps it reachable with the lid closed; it offers no watchdog action. When a Mac is offline the panel says what to check, in the same words as [troubleshooting.md](troubleshooting.md): on New session when the picked machine is offline, at the top of the machine's page, and from "What to check" on the session's "Mac offline" line. It offers the watchdog's Restart (or Start, when the agent stopped after repeated crashes) only while the watchdog itself is beating, behind the usual confirmation, and has Copy keys for the two commands. Telegram's machine card for an offline machine carries the first two checks and "Watchdog alive - Restart below" when it is.

## Version gate

Features that need the agent's new frames or start arguments (the live mode chip, attachments, autocomplete, Changes, fork, worktrees and worktree removal) need agent 0.4.0 or later. The panel hides the chips, attach button, suggestions and Changes tab for a session on an older agent and says in Session info "Update the agent on <machine> for live mode switch, attachments, autocomplete and Changes". Core refuses a fork, a worktree start (also a schedule with a worktree) and a worktree removal for such a machine with "<machine> runs agent <version>; update it to 0.4.0 first" (an unknown version counts as older). A fork from a chosen message needs agent 0.8.0: the panel shows no Fork from here for an older agent (or one that never said its version), core refuses it for an older agent with "<machine> runs agent <version>; update it to 0.8.0 first", and a whole Fork still works there. Plain starts, archive, schedules and everything else work with any agent. Update an agent from the watchdog's Update (the release tag) or `uv tool install --force '<WM_AGENT_INSTALL>'`.
