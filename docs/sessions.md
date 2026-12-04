# Sessions and notifications

How a Claude Code session lives in Tether, from its start to its end, and how the owner hears about it. The parts named here are described in [architecture.md](architecture.md). Using the panel and the bot is in [guides/panel.md](guides/panel.md) and [guides/telegram.md](guides/telegram.md).

## Where a session starts

| Origin | Started by | Chat | Terminal and typing |
|---|---|---|---|
| `platform` | the panel (New session, Continue from History, Resume, Fork), Telegram, or a schedule | yes | yes |
| `local` | `tether run` in a terminal, or plain `claude` once `tether install --alias` added `alias claude='tether run'` | yes | yes |
| `external` | a plain `claude` started by hand | read-only | no; "Resume in platform" once it has ended |

- **Platform.** The front asks core, core queues a `start` (or `resume`) command, and the agent opens the session. Every start carries a model, an effort and a permission mode from the one list in `panel/web/src/lib/sessionOptions.ts`. The agent refuses a mode in the Mac's `forbidden_modes` at start, and a live switch never reaches one, in a session of any origin.
- **Local.** `tether run` registers the session with core, and core queues a `start` for it, so the agent stays the only owner of its tmux panes. Then `tether run` attaches the terminal to the new pane. If the agent is down, the Mac is not paired, or core refuses, `tether run` runs the real `claude` directly and says why. Every argument goes to `claude`, and none is checked against `forbidden_modes`: `tether run --dangerously-skip-permissions`, or `claude --dangerously-skip-permissions` through the alias, starts a typable session in `bypassPermissions` even when that mode is forbidden. A `permissions.defaultMode` in a `settings.json` is not in the argv, so it is not checked either.
- **External.** The global hook reports any `claude` on the Mac. The agent registers it with core under `(machine, claude pid, pid start time)`, because macOS reuses pids. It re-checks that pair every 3 s and on every connect, and reports the session gone once the pid is dead or belongs to a newer process.
- **History.** Each Mac's past conversations are read live from Claude Code's transcripts over the agent's websocket and never stored. Continue starts one as a platform session with `resume_from`.
- **Schedules.** A schedule starts a platform session at a wall time in its own zone (`America/New_York` by default), or on a recurrence: once, daily on chosen days, every 15 minutes to 7 days, or monthly. Core never queues a start for a sleeping Mac. The run waits as `waiting` and starts at the first heartbeat inside the catch-up window (12 hours by default, at most 48), otherwise it is `missed` with one notice. Overlap is `skip` (the default), `wait` or `parallel`, and it counts the previous run only while that run is `starting`, `running` or `needs_input`; a session idle at its prompt never blocks the next run. A spring-forward time runs after the gap, a fall-back time runs once, and an interval counts absolute minutes, so a clock change never moves it. Telegram creates schedules only from preset buttons on a session card; the full form is the panel's.

## tmux

Platform and local sessions run in the agent's own tmux server on the private socket `wm`. The owner's default tmux server is never touched.

- **Name.** Each session is `cs-<id>`, where `<id>` is core's session id. Every target is the exact form `=cs-<id>:`.
- **One call to open.** The session is created with `remain-on-exit` on and a `@wm_generation` option, in one tmux invocation, so it never exists without either. Each resume increments the generation and respawns the dead pane.
- **No owner text in tmux.** The pane runs `python -I -m wm_agent.launch <spec>`. The 0600 spec holds the argv, the folder and the environment; the launcher reads it, deletes it and execs `claude`. The pane pid is the `claude` pid.
- **No outer session's identity.** A tmux server keeps the environment of whatever started it, so a server started from a shell inside a Claude Code session would hand that session's id, pid, messaging socket and token to every pane. The launcher drops those names before it applies the spec's environment, and the agent starts the server without them. The list is `SESSION_SCOPED` in `agent/wm_agent/launch.py`; the names are in [Claude Code facts](reference/claude-code.md#environment-of-a-child-process). It is a denylist: everything else the owner sets for `claude`, such as `ANTHROPIC_BASE_URL`, `CLAUDE_CODE_USE_BEDROCK`, a proxy or a CA bundle, still reaches the session, and the spec's own values win over the server's.
- **Capture.** `tmux pipe-pane` appends the pane's bytes to `panes/cs-<id>.log` in the agent's state folder, capped at 8 MiB with the last 2 MiB kept. A 256 KiB ring in memory replays the latest screens to a viewer that just attached.
- **After the end.** A pane is kept after `claude` exits until core has the end. A pane that exited or crashed then lingers for 10 minutes, so its last screen can be read with `tmux -L wm attach -t cs-<id>`. A pane stopped from Tether closes at once.
- **Attach.** Any session can be watched in a terminal on its Mac with `tmux -L wm attach -t cs-<id>`; the Mac app's "Attach in Terminal" does the same.

## Which session an event belongs to

The global hook runs inside every `claude` on the Mac, so the agent decides which session each record belongs to before it forwards it.

1. A record the agent wrote itself (`wm.ended`, `wm.startup_timeout`) keeps its ids.
2. A record from a pane the agent opened belongs to that session only when its `claude` pid is that pane's pid. `WM_SESSION_ID` is inherited by a nested `claude -p` too, so a nested run becomes its own external session.
3. Everything else is external, keyed by `(claude pid, pid start time)`. A `SessionStart` from a known pair (after `/clear`, `/resume` or a compaction) stays on the same row.

## States

| State | Means |
|---|---|
| `starting` | The start is queued or the pane is opening |
| `running` | Claude is working on a turn |
| `needs_input` | A dialog or a wait needs the owner; the kind says which |
| `idle` | Claude is at its prompt |
| `ended` | The session is over; the end reason says how |

| `needs_input` kind | Raised by |
|---|---|
| `permission` | A tool permission dialog |
| `question` | An `AskUserQuestion` dialog |
| `elicitation` | An MCP server's form |
| `notify` | Claude Code's own "waiting for your input" notice |
| `ask` | `tether ask` from inside the session |
| `startup` | No hook 20 s after a start or resume, for example the folder-trust dialog that draws before the first hook |
| `quota` | The usage-limit menu |

Until a session's first hook after a start or resume, the agent types no message from the panel's message box or a Telegram reply into it, and presses no Shift+Tab for the mode chip, because the folder-trust dialog may be on screen and a key would act on it. The panel says "Not sent - a dialog is open" and keeps the text in the box, and the mode chip says "Off while a dialog is open". Telegram answers "Answer in the panel", since the session has no answer buttons yet: the panel's terminal view still types, and that is where the dialog is answered.

Open dialogs are markers on the session row, so they survive a core restart. A marker's id is never reused. An answer from the panel or Telegram clears its marker once the agent has sent the keys, and `/clear` drops the markers a terminal answer leaves behind.

The main transitions:

- `SessionStart` from a start, resume or fork: `running` if the session was given a prompt, else `idle`.
- `UserPromptSubmit`: `running`, and the open markers and the last error are cleared.
- `PermissionRequest`, an `AskUserQuestion`, an elicitation, a waiting notice, `tether ask`, the startup check or the usage-limit notice: `needs_input` with that kind.
- `Stop`: `idle`, unless background subagents are still running.
- `StopFailure`: `idle`, with a "failed" notice, or a silent "paused" notice for the usage limit.
- Claude Code's idle reminder on a session that is already idle is not activity: it changes nothing, and a read session stays read.

An event of an older generation, or for an ended session, is recorded and changes nothing.

| End reason | When |
|---|---|
| `stopped` | The owner stopped it from Tether |
| `exited` | `claude` exited with status 0 |
| `crashed` | `claude` exited with any other status |
| `vanished` | Its pane was missing from two non-null snapshots in a row |
| `rebooted` | The Mac's boot time is later than the session's start |
| `start_failed` | The start was refused, or never appeared in a snapshot |

A stop presses Ctrl-C twice, sends SIGTERM to the pane pid at 5 s and SIGKILL at 15 s, and gives up at 17 s. The pane stays until the agent sees it dead; then the end is reported and the pane is closed.

## A Mac that goes away

- **Silence moves nothing.** A machine whose last heartbeat is older than 60 s is drawn offline, and its live sessions read "unknown - machine offline". A Mac asleep (see Machine down and back) is drawn asleep instead, its live sessions read "unknown - machine asleep", and nothing starts on it until it wakes. That is computed when the row is read and never stored. A sleeping Mac never turns its sessions into failures.
- **Vanished.** A session ends `vanished` only after two non-null snapshots in a row leave it out. A snapshot of `null` (tmux could not be listed) changes nothing. The absence counter lives in core's memory, so a core restart can only delay a `vanished`.
- **Rebooted.** Every heartbeat carries the boot time. A session that started before it ends `rebooted`, and one "restarted" notice per boot names how many sessions ended.
- **Commands to an absent Mac.** A command not claimed within 60 s expires ("machine unreachable"), so nothing queued while a Mac sleeps runs when it wakes. A schedule waits instead, as above.

## Resume, fork, archive

- **Resume** respawns the same conversation in the same pane name with the next generation. A resume always sends a model, an effort and a mode, and core refuses to resume a local or external session without them. The Resume dialog fills in the session's own values, or the New session defaults where it has none.
- **Model and effort** change only through a confirmed restart: stop, wait for the end, resume with the new value. It is offered while the session is idle or waiting.
- **Permission mode** switches live. The agent presses Shift+Tab and reads the mode back from the screen footer; the chip shows the acknowledged mode until the transcript confirms a newer one.
- **Fork** resumes the source conversation under a new session id. It may run while the source runs.
- **Fork from a chosen message** (`fork_at`, the `uuid` of one of the owner's prompts in the transcript) starts the fork from a copy that ends with that prompt's turn. The agent reads the source's transcript once, never writes it, and writes the copy as the new conversation `<new id>.jsonl` in the project folder of the folder the fork runs in (the new worktree's, for a fork in a new worktree): every line up to the next prompt, without the lines Claude Code writes for that prompt ahead of it (its `queue-operation` pair, its file-history snapshot, a `/compact`'s boundary, summary and caveat), `sessionId` and a `session_id` naming the source set to the new id, malformed lines left out, as a 0600 `.tmp` linked into place, so an existing file is never replaced. The fork has no `/rewind` backups of the edits before the cut ([Claude Code facts](reference/claude-code.md#forking-from-a-message)). Then it resumes that id; a fork's message is its first prompt as usual. A prompt here is a top-level `user` line that is not a subagent's, not Claude Code's own text (meta, a compaction summary, a task notification, a command's or a `!` shell's output, an interruption) and holds no tool result; a slash command counts as a prompt. The start fails with "message not found in this conversation" when no line has that `uuid`, and with "message is not a prompt" when the line is something else; a fork never falls back to a whole copy. The agent logs only how many lines it kept and left out. It needs agent 0.8.0, and core refuses `fork_at` for an older agent.
- **Archive** applies only to an ended session. Unarchive or a resume brings it back. "Archive ended" archives every ended session at once. Archiving also deletes the session's Telegram topic, if it has one.

## Worktrees

"New worktree" starts a session on a new branch `wm/cs-<id>` from the repository's last commit, checked out at `<repo>/.claude/worktrees/cs-<id>`. `/.claude/worktrees/` is added to the repository's `info/exclude`, so the main tree stays clean. Claude Code trusts the worktree through the repository folder and resumes from it.

24 hours after the session ended, core asks the Mac to remove the worktree, and retries hourly while the Mac is away. The agent removes it only when all of these hold:

- it has no uncommitted changes;
- its branch has no commits beyond the base recorded at creation;
- no other session works in it;
- it holds no ignored file a tool cannot make again. A `.env` or notes file blocks removal; `node_modules`, `.venv`, `dist`, `build`, `target` and caches do not.

Otherwise it is kept and flagged "has changes" in Session info and on the Telegram card. The branch is always kept and git is never forced. Scheduled runs follow the same rule. "Remove worktree" removes it by hand once the session has ended.

A session whose worktree was removed cannot be resumed: core answers "Its worktree was removed - Duplicate it instead". A fork keeps its source's folder, so a fork or any other session whose folder was inside a removed worktree is refused on Resume and as the source of a Fork, with "Its worktree was removed - Duplicate cs-<id> instead" naming the worktree's own session. While a removal of that worktree is queued or running, the same Resume and Fork are refused with "Its worktree is being removed - try again in a minute".

A schedule made from a session (the Telegram card's Schedule button, or the panel's "Repeat on a schedule") takes a worktree session's repository, in the same subfolder, and starts every run in a new worktree. A fork whose folder is in another session's worktree is treated the same way, whether or not that worktree was removed, so its runs never work in that folder. Core's session detail names that worktree's path and repository in `in_worktree` for the panel's form.

## Attachments

Files from the phone or the browser go from the panel to the agent in chunks over the websocket. They land in `attachments/cs-<id>/` in the agent's state folder: folder 0700, files 0600, 10 MiB per file and 100 MiB per session. Every open refuses a symlink. The agent puts the file's absolute path into the message box, and Claude reads it with its Read tool.

Every start, resume and fork grants that folder through `--settings '{"permissions":{"additionalDirectories":[...]}}'`, which asks nothing. `--add-dir` is not used, because outside a trusted folder it opens a trust dialog on every start. Only the last `--settings` applies, so a `tether run` session whose own arguments carry `--settings` gets no grant, and its first Read of an attachment asks. The agent deletes files older than 7 days in an hourly sweep. Core never stores the bytes, and nothing logs them.

## Notifications

Core writes every notice into its `notifications` outbox in the transaction that records its trigger. Two consumers read it on their own lanes: the telegram service (one delivery per linked chat) and the panel's web push sender.

| Kind | When |
|---|---|
| `needs_input` | A session needs the owner: a dialog, a question, `tether ask`, a startup screen, a usage limit |
| `failed` | A platform or local session did not start, crashed or vanished, or Claude stopped with an error. A clean exit, a stop and a reboot send none |
| `report` | `tether report` from inside a session |
| `paused` | A session hit the usage limit (silent) |
| `machine_down`, `machine_back` | A Mac went silent for 15 minutes, and came back (silent); never for a Mac asleep |
| `restarted` | A Mac rebooted and its sessions ended |
| `command_not_done` | A stop, account switch or worktree removal never ran: it expired, got no answer or failed |
| `watchdog` | An owner command to the watchdog (start, stop, restart, update), or the watchdog's own restart, giving up, or launcher fallback |
| `schedule` | A scheduled run started or was skipped (silent) |
| `schedule_missed` | A scheduled run was missed or could not start |
| `live` | A session's live status message: one per turn, edited as it runs, waits and finishes (silent, off until turned on; [the bot](guides/telegram.md)) |
| `remote_action` | A session was started, resumed or typed into, or a Mac's account switched, from the panel or Telegram (silent; [why](security.md#actions-from-the-panel-or-telegram)) |
| `pr` | A session's pull request: CI failing, a merge conflict, changes requested, merged, or CI passing again after it failed (silent; [how](#pull-requests)) |

In a bot with topic mode on, `needs_input`, `failed`, `report`, `paused`, `command_not_done`, `live` and `pr` for a session go to the session's own Telegram topic, and `schedule` with a session goes there when that session already has a topic in the chat. `machine_down`, `machine_back`, `restarted`, `watchdog`, `schedule_missed`, `remote_action`, an account switch that did not run, the link, unlink and test notices, and any notice of an archived session go to the main chat.

- **Dedupe keys** decide how often a notice can ever be sent: per triggering event for repeatable ones (needs input, failed), per generation for once-only ones (end, report, startup timeout), per boot for the restart notice, per outage for machine down and back.
- **Levels.** Each kind is `normal`, `silent` or `off`, and quiet hours make every notice silent. `needs_input`, `failed` and `machine_down` can go silent but never off. Core applies the levels when a delivery is claimed. Levels and quiet hours are global; mute is per chat.
- **Default levels.** A notice makes a sound only when the owner must act. A kind the owner never set is `normal` for `needs_input`, `failed`, `machine_down`, `command_not_done` and `watchdog`, and `silent` for `report`, `paused`, `machine_back`, `restarted`, `schedule`, `schedule_missed`, `remote_action` and `pr`, and `live` is `off` until the owner turns it on (`DEFAULTS` in `core/wm_core/tgsettings.py`). A restart is most often the owner's own, and a Mac that stays down has already sounded "offline"; a missed run follows an offline Mac the same way. A level the owner saved always wins, and only saved levels are stored, so a kind never set follows the default. Some notices are written silent whatever their kind's level: a paused session, a Mac back, a scheduled run's start or skip, the watchdog's own successful restart, a watchdog command's request, progress and success, a worktree removal that did not run (the worktree just stays), and the link and unlink notices. The test notice makes a sound.
- **Watching.** While the owner watches a session in the panel, that session's own notices (`needs_input`, `failed`, `report`, `paused`) are silent: Telegram delivers them without sound, so the chat history and the answer buttons stay complete, and web push skips them. Watching means the session's screen is open in a visible tab that had a click, pointer move, key, touch or mouse wheel in the last 2 minutes; a scroll alone does not count, because the chat scrolls itself while it streams. The panel reports the watched sessions to core, which holds them in memory for 45 s after each report; a core restart or a panel that stops reporting sends every notice as usual. A kind set `off` stays off, and machine, watchdog, command and schedule notices are never affected. It is on by default; *Quiet while I watch in the panel* in the bot's Settings turns it off (`watching` in the Telegram settings).
- **Machine down and back.** A Mac silent for 15 minutes gets one "offline" notice; "back" is silent. A Mac asleep gets neither: its last heartbeat had the lid closed with sleep allowed, or came from a dark wake (Power Nap or a maintenance wake, which falls asleep again). A dark wake's beat does not close an outage either; the next full wake does. The down notice also waits until core itself has ticked for 15 minutes without a gap over 5 minutes, so a core or database outage is never reported as every Mac down. A Mac that never sent a heartbeat is skipped.
- **Answer buttons.** A needs-input notice carries the buttons of the dialog it reports: Allow, Allow always and Deny; one per option of a single-select question; the values of an enum or boolean form; one Answer button for a question dialog of several questions or with a multi-select question. The labels are the dialog's own, in its order; a permission's allow is green (`success`) and its deny red (`danger`). Buttons are offered only while exactly one marker is open and are consumed atomically on a press. Anything else says "Answer in the panel". With several chats, the first answer wins. A press takes the buttons off; once the keys are sent, the notice is edited in place to end with one line of the choice and the time, "✔️ Yes · 10:42", the time a `<tg-time>` the reader's client shows in the reader's zone.
- **A whole answer.** A question dialog of up to 4 questions, or with a multi-select question, is answered as a whole: core keeps every question with its options on the marker and offers them (`questions`) instead of buttons. In Telegram, Answer turns its message into the first question and each step edits that message: a single-select option picks and moves on, a multi-select option ticks itself (☑) and Next moves on, Other... asks for the text with a force reply, Back goes one step back. The last step lists every answer above Submit and Start over. The answer taken so far lives in the bot process only: after a restart the next press starts again from the first question, and a reply to an old Other... prompt says the answer was lost. The panel shows the same steps in the session's answer card. Submit sends `answers`, one `{picks, other}` per question, to `POST /api/sessions/<id>/answers`; core consumes the marker once and answers the keys of the whole dialog, the free text typed inside them, measured in [reference/dialog-keys.md](reference/dialog-keys.md#several-questions). The free text is one line of up to 1000 characters and is never stored: the recorded `core.answered` event keeps the picks and whether each question had text. The message then lists the answers and ends with "✔️ Answered · 10:42"; a send that did not land reopens the dialog and keeps the review for another Submit. A menu past row 9 still says "Answer in the panel".
- **Replies.** A reply to a session's notice types into that session through the panel, after these checks in order: an "Other..." prompt, `/model` or `/effort`, an ended session, a read-only external session, an open dialog, a startup or usage-limit menu, a lone `/word` that is not a built-in. "Sent" is said only after the agent acked the keys. A reply while the panel holds the keyboard gets "Panel is typing - not sent". Text typed in a session's Telegram topic runs the same checks in the same order as a reply, except that an open dialog always answers "Answer in the panel", since the typed text carries no buttons; the bot's own commands, such as `/home`, still open their screens in the topic. A reply in a topic to a message that is no notice also types into the topic's session. Text in a topic that belongs to no session, sent or replied, is a new session's draft, as in the main chat; its card opens in that topic, and Start binds the topic to the new session.
- **No per-turn "done".** Tether sends no notice for a finished turn or a clean exit.

### Pull requests

For each live session it started, the agent reads the pull request of the branch checked out in the session's folder, every 2 minutes, with the Mac's own signed-in `gh`: the newest pull request of that branch from the repository itself, open or not; a pull request from a fork is not the session's. A session on `main`, `master`, `develop`, `dev` or the repository's default branch has none: that branch's pull request is the project's release. Without `gh`, or signed out of it, nothing is read and the last state stays. A session started outside the platform is not followed, and an ended session keeps its last state. Only the number, the link and the states reach core, never a title, a comment or a check's log ([the heartbeat](reference/protocol.md#heartbeat)).

The session shows one status, the first that holds: Merged, Closed, Conflict, CI failing, Changes requested, CI running, Approved, else Open (Draft for a draft). A change into CI failing, Conflict, Changes requested or Merged, and CI passing again after CI failing, sends one `pr` notice with a Pull request button; sessions that share a pull request get one notice between them. The first state a session gets sends nothing.

### How a message reads

Words are made where the notice is made (core's builders and the watchdog's results), so web push gets the same text as Telegram.

- A bold one-line headline: one emoji, the status in words, a middle dot and the subject, as in "⏸️ Needs your OK · Fix login bug". It is what a push preview and the chat list show. The subject is the session's title ("Fix login bug", else "Session 42"), the machine's name or the schedule's name. Never `cs-42`, command ids or labels unless nothing else tells two things apart. It is the only emoji core writes into a notice and says the status at a glance: ⏸️ waiting for the owner, ❌ failed, ⚠️ a warning, 🔴 offline, ✅ done, 🟢 back, ⏳ in progress, ▶️ started, ⏭️ skipped, 💤 paused, ℹ️ information. A notice in a session's own topic keeps its subject too.
- At most one meaning line of 200 characters: no raw tool output, exit codes, URLs, paths or launchctl commands.
- Optionally one italic context line (machine, time). Content the owner asked for (a question, a report's summary) goes in a quote that expands, cut at 600 characters, after core has replaced secret-like text in it with `[secret hidden]` ([security.md](security.md#never-stored-never-logged)).
- A report whose summary is longer than the quote is followed in Telegram, silently and in the same chat and topic, by the whole summary as a file `report-<session id>.md`, with the session's name as its caption. It is the summary core stored, secret-like text hidden; a claimed delivery of a `report` carries it as `document` when the notice's quote was cut from it, so a later generation's report never follows an older notice. The bot uploads it from memory. A file Telegram does not take is logged with ids only, and the notice stays delivered.
- A notice is 2-4 lines on a phone, with single line breaks between them. Telegram's limits always hold: 4096 characters for a plain message, 32768 for a rich one. The product is called Tether wherever a name appears.
- Telegram gets a notice as a rich message while the bot has rich messages: the headline as a bold paragraph, the meaning, the quote folded under Details and the context line in italics. When Telegram refuses the rich form, the same notice goes as plain HTML, the quote an expandable quote; when Telegram cannot parse that either, as plain text. A 404 to the rich call turns rich off for the bot until it restarts or gets a new token. A needs-input notice with answer buttons always goes as plain HTML, because a press edits the notice from its own text, which Telegram hands back only for a plain message. An edit of a thread's message tries the rich form and then plain HTML; no form is stored anywhere.
- A failure keeps a short reason. The raw output stays behind a Show output button, which reads the full detail from core when pressed and replies with it.
- Buttons are a verb and an object where Tether names them: a session's notice ends with Show session (its card in the chat) and Open in panel. Answer buttons keep the dialog's own labels. Short labels share a row: three to a row while each is at most 10 characters, two while each is at most 16, and a longer one has a row of its own, so "Yes" and "No" sit side by side and a long "Yes, don't ask again here" stands alone. Link buttons never share a row with the answer buttons; Show session sits beside them in the last row.

### One action is one message

A multi-step action, such as a watchdog Update (requested, claimed, done or failed), or a session's turn in its live status (`live:<session id>`), is one message edited in place. Its outbox rows share a `thread_key` and carry a `thread_step`:

| Step | In Telegram |
|---|---|
| `first` | Sent without sound; when the thread already has a message (a live status's next turn), that one is deleted first, so the new one is at the bottom |
| `progress` | Edits the thread's message (no sound) |
| `final_ok` | Edits the thread's message (no sound) |
| `final_fail` | Deletes the message and sends a new one, so a failure makes a sound |

A claim takes the newest undelivered step of a thread in that chat and marks the older ones suppressed, so a backlog after a bot outage becomes one message showing the latest state; when the backlog held a `first`, a `progress` or `final_ok` is leased as a `first`. An edit Telegram refuses because the message is gone or can no longer be edited falls back to a silent send. The `first`, `progress` and `final_ok` steps are written silent, so only a failure makes a sound or reaches web push. Watchdog commands and the live status use threads. The watchdog's result carries a one-line summary of at most 160 characters from the step that failed; for a watchdog that sends none, core writes a plain line.

### Web push

The panel pushes the same notices to installed devices with Web Push: end-to-end encrypted, with VAPID keys the owner makes and no third-party account. Subscriptions are stored in core. A notice is pushed only when its kind is at level `normal` right now (not silent, not in quiet hours, not off), it is under 10 minutes old, and it is not addressed to one Telegram chat, so an outage or a deploy never floods the phone. The text is cut to 200 characters. A device that answers 404 or 410, or fails 20 times in a row, is dropped. On an iPhone, push needs the panel installed to the Home Screen. Without both VAPID keys the sender does not start and Settings says push is not configured.

## The Telegram bot

The owner brings the bot. In the panel (Settings > Telegram) the owner pastes a BotFather token; the panel checks it with Telegram's `getMe` and core stores it encrypted (see [security.md](security.md)). The bot is screen-based: a button edits the screen it is on, and a command sends a fresh screen.

- **Core is the truth.** Every 30 s the telegram service reads core's bot config: a version, whether a bot is configured, and the linked chats with their mute flags. On a new version it reads the token once, checks it with `getMe`, reports the result and swaps its client, so a new token is in use within about a minute without a redeploy. A token in use is checked again every 10 minutes. With no bot configured, the poll and delivery loops idle and the healthcheck stays green.
- **The env pair is only a seed.** `WM_TELEGRAM_BOT_TOKEN` and `WM_TELEGRAM_CHAT_ID` are optional. A service that has both, facing a core with no bot row, imports them once (token encrypted, that chat linked). From then on core is the truth, also after Remove bot, so an old env value never brings a removed bot back.
- **Linking chats.** A private chat sends `/start`. The bot asks core for a code (8 symbols shown as `XXXX-XXXX`, random, stored only as sha256, single use, valid 10 minutes), and the owner enters it in the panel. Every linked chat has the owner's full control, and the Link dialog says so. Groups, supergroups and channels are ignored. An unlinked private chat gets its code and then, at most once an hour, a "not linked" line. A button press from an unlinked chat gets a toast and no core call.
- **Deliveries are per chat.** Every notice goes to every linked chat that is not muted, unless it names one chat (the link, unlink and test notices). Deliveries are made in the notice's transaction, so a chat linked later does not get older notices. A chat that blocked the bot refuses only its own deliveries; its panel row says so, and nothing is unlinked automatically. Replies resolve by chat and message id, because Telegram message ids are per chat.
- **Who can change what.** The routes that change the bot or the chats require the panel as the caller, so they are reachable only through Access, never with the bot's own token. The bot's token has a separate scope for reading its config and the one token route.
- **Topics.** In a bot with topic mode on, a session's notices go to a topic of its own in the private chat, so each session reads as its own conversation. A session started from the bot's new-session card gets its topic at Start: the topic the card is in, or else a new one. Any other session's topic is made on its first notice in a chat other than a scheduled run's "started" or "skipped" line, or by the Topic button on the session card. A topic the bot makes is named after the session title (secrets hidden) or "Session N". A resume reuses the topic; a fork is a new session and gets its own; an ended session keeps its topic. Archiving the session deletes the topic and its messages. Unlink, a token of a different bot and Remove bot drop the bindings. A topic the owner deleted by hand is made again on the next notice or Topic press. When Telegram refuses to make a topic or to send into it, the notice goes to the main chat on the same turn; when Telegram or core cannot answer for the moment, the notice waits for a later turn. With topic mode off, everything stays in one chat. Quiet hours, levels, mute and watching apply unchanged; core still decides them when a delivery is claimed.
- **Replace and remove.** A new token of the same bot keeps the chats. A token of a different bot unlinks every chat and open code first, after a confirm, because each chat has to start the new bot. Remove bot tells each chat, best effort, and unlinks them all.
