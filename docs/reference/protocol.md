# Protocol

Three interfaces carry data between Tether's parts. This page is their reference.

| Interface | Between | Carried by |
|---|---|---|
| [Machine API](#machine-api) | the agent and core | HTTPS requests with a bearer token |
| [Agent socket](#agent-socket) | the agent and the panel | one websocket per Mac, opened by the agent |
| [Mac app contract](#the-mac-app-contract) | the `tether` CLI and the Mac app | JSON on stdout and two state files |

Inside a Mac, hooks and `tether ask`, `report` and `meta` reach the agent through [the spool](#the-spool), a folder of files, and the agent reaches each platform session's Claude through [the bridge socket](#the-bridge-socket).

The agent is the only part that talks to Claude Code and tmux. Everything it sends to core is built from an allowlist of fields: prompt text, tool input and output, file contents and tokens are never sent to core or logged.

## Machine API

Every request carries `Authorization: Bearer <machine token>` and a JSON body, and uses the server saved by `tether pair` or `tether join`. Core answers JSON.

`CoreClient` (`agent/wm_agent/http.py`) retries transport errors and 5xx answers on a ladder of six attempts when a caller asks for it, and returns a 4xx at once. A request that went out whole and got no answer (a read timeout, a dropped connection) is marked as possibly sent.

| Request | Used by | Purpose |
|---|---|---|
| `POST /api/machines/pair` | `tether pair` | Trade a pairing code for `machine_id` and a token (no token yet) |
| `POST /api/machines/join`, `/join/poll`, `/join/cancel` | `tether join` | Ask to connect without a code, poll for approval, withdraw the request |
| `GET /api/machine/whoami` | the agent | The machine's name, and the check the panel makes for a socket |
| `POST /api/machine/heartbeat` | the agent | Liveness, tmux snapshot, accounts, recent folders |
| `POST /api/machine/commands/claim?wait=25` | the agent | Long-poll for the next command |
| `POST /api/machine/commands/<id>/result` | the agent | Answer a claimed command |
| `POST /api/machine/events` | the agent | A batch of spooled events: hook records and the runtime's `agent.*` events |
| `POST /api/machine/sessions` | the agent | Register a `claude` the agent did not start (an external session) |
| `GET /api/machine/external-sessions` | the agent | The external sessions core holds, checked again after an outage and every 60 s |
| `POST /api/machine/sessions/<id>/handoff` | `tether continue` | Continue on the Mac for a session of this Mac |
| `GET /api/machine/sessions/<id>/handoff` | `tether continue` | Whether that handoff still goes, polled while it waits |
| `PATCH /api/machine/name` | `tether machine rename` | Rename this Mac |
| `POST /api/machine/watchdog-installed` | `tether install --watchdog` | Record that the watchdog is installed |
| `POST /api/machine/watchdog`, `/watchdog/events`, `/watchdog/commands/claim`, `/watchdog/commands/<id>/result` | the watchdog | Its own heartbeat and events, and the owner's start, stop, restart and update commands |
| `GET /api/health` | `tether doctor`, the watchdog | Whether core answers |

### Heartbeat

Every 15 seconds the agent posts `{agent_version, cswap_version, pid, boot_time, roots, sessions, power}` and, when they changed or are due, `accounts` (Claude's read from `cswap list --json` every 60 seconds or after an account switch, Codex's from each `codex_homes` folder every 5 minutes), `recent_folders` (every 5 minutes) and `agents`. `sessions` is the snapshot of the tmux sessions the agent owns: for each, `session_id`, `generation`, `pane_dead`, `exit_status` and `pane_pid`.

- Before every snapshot the agent flushes the spool, so after an outage core sees the agent's own end events before a snapshot that omits the session.
- `agents` is the list of agents the Mac runs, `[{agent, version, signed_in, models, default_model, modes, capabilities, min_version, below_min}]`, each model `{value, label, efforts}` (`efforts` empty when the model takes none of its own). `agent` is a name of the shape `^[a-z][a-z0-9-]{0,31}$`: core holds no list of agents, an agent is what a Mac reports. `modes` is the list of Tether's mode names (`ask`, `auto_edit`, `plan`, `auto`, `allowed_only`, `full`) the agent keeps, and `capabilities` a map from the capability flags to booleans, the table `agent.identified` carries (`live_mode`, `live_model`, `live_effort`, `questions`, `plan_mode`, `resume`, `fork`, `fork_at`, `chosen_session_id`, `gates_commands`, `usage_windows`, `slash_commands`, `continue_on_mac`; a flag left out reads as false). Core keeps only these keys, refuses a malformed list with 400 (a mode that is not Tether's name or is listed twice, an agent listed twice, a flag that is not listed or not a boolean, a missing `modes` or `capabilities`), and keeps the last list when a beat leaves the key out. A start or resume is checked against it: an agent the Mac has not listed is 409 `agent_not_reported`, a `model` that is not one of that agent's `value`s is 400 `unknown_model`, an `effort` that is not a token of the shape `^[A-Za-z0-9._-]{1,32}$` is 400, one outside the model's `efforts` (Tether's levels `low`, `medium`, `high`, `xhigh`, `max` when it has none) is 400 `bad_effort`, and a `permission_mode` outside the entry's `modes` is 400 `bad_mode`. A schedule is checked the same way when it is saved and again when a run starts. `min_version` is the first version of the agent Tether runs (an ACP profile's minimum, null for an agent without one) and `below_min` whether the Mac's version is older; such an agent is not started, reports `signed_in: false`, and the fronts say "Update <Agent> on <Mac> - it needs <min_version> or later" instead of the sign-in line. Core keeps both, a string or null and a boolean, storing null and false when a beat leaves them out. Claude's entry may also carry `auto_switch: {running}` (a boolean: cswap's automatic account switch is on and alive on the Mac); another agent leaves it out. Core stores it as sent, refuses any other shape with 400, and serves it with the entry in `GET /api/machines`'s `agents`, where a front reads it.
- `accounts` is one list for every agent, `[{agent, id, label, active, signed_in, usage}]`. `id` is an integer from 1 and names one account of its agent (Claude's is its cswap number, Codex's the position of its home); `label` is the name the owner knows it by, at most 200 characters; `active` marks the account a session of that agent without an `account` runs on, at most one per agent; `usage` is `{fiveHour: {pct, resetsAt}, sevenDay: {pct, resetsAt}}` or null (each window may be null or hold null values, `pct` a number, `resetsAt` a string; no other key is kept). An email reaches core only as a `label`. Core keeps only these keys and refuses a malformed list (a repeated `agent` and `id`, two active accounts of one agent, a longer label, a usage of another shape) with 400. A stored `accounts` that is not a list reads as no accounts. A start or resume that names an `account` must name one of that agent's accounts on that Mac (400 `unknown_account`), and the `switch_account` command, which is cswap's, one of Claude's.
- How the agent fills `accounts`: Claude's entries come from cswap (`id` the account number, `label` its alias, else its email, `signed_in` true), Codex's from a short-lived `codex app-server` per `codex_homes` folder, run with that folder as `CODEX_HOME` and without `OPENAI_API_KEY`, `CODEX_API_KEY` and `ANTHROPIC_API_KEY`, which answers `account/read` and `account/rateLimits/read` within 10 s (`id` the folder's position, the first `active`, `label` the account's email, else "Codex <id>", `usage` from the 300-minute and 10080-minute windows; a folder that answers it has no account, or whose server refuses, is `signed_in: false` with no usage; a read that does not end, by a timeout, a busy one-shot lock or an early exit, keeps that folder's last entry and is tried again after a minute, and a first read that does not end sends no Codex account yet; a Mac where `codex` does not start has none; a label is cut to 200 characters). The Codex read runs on its own thread and the beat takes its last result. A Mac without cswap installed still sends its Codex accounts; a cswap read that fails keeps Claude's entries as the last read that worked left them, and before one worked leaves them out, so the other agents' accounts still go. Claude's entry in `agents` carries `auto_switch` from the same cswap read, and Codex's `signed_in` follows its first account's last read.
- How the agent fills Codex's entry in `agents`: at start and when `codex --version` changes (checked hourly, on its own clock, so an agent that does not answer never hurries another's check), a short-lived `codex app-server` in the first `codex_homes` folder, in the same environment as the accounts read, answers `model/list` (one page of up to 200 models) and `account/read` within 20 s; models marked hidden are left out, `efforts` are the model's `supportedReasoningEfforts`, `default_model` the one marked default, `signed_in` whether the folder has an account. Every entry carries the agent's `modes` and `capabilities` from the agent's own table.
- How the agent fills an ACP agent's entry in `agents` (Hermes, agy, OpenCode): at start and when `<agent> --version` changes (checked hourly, on its own clock), a short-lived `<agent> acp` in `<state dir>/probe/<agent>/`, with `WM_BRIDGED=1` and without `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `CODEX_API_KEY` and `CODEX_HOME`, answers `initialize` and one `session/new` in that folder within 20 s; no prompt is sent. The new session's config option of category `model` gives the models (`value`, its `name` as `label`), the one of category `thought_level` every model's `efforts`, and the model option's `currentValue` the `default_model`. `modes` are the Tether modes the agent's profile maps (`ask` alone for one that maps none), and `capabilities` follow what the agent offered: `live_mode`, `live_model` and `live_effort` from the config options (`live_mode` never for OpenCode, which reads its permissions at start), `plan_mode` for an agent whose profile maps `plan` (agy, OpenCode), `resume` from `loadSession` or `session/resume`, `fork` from `session/fork`. A `session/new` answered `auth_required` (-32000) is `signed_in: false` with no models, and so is an agent older than its profile's minimum version, which is not started; `signed_in` comes only from that answer, never from the `authMethods` of `initialize`, which an agent lists signed in or not. A probe that gets no answer keeps the last entry. Any agent's entry that is `signed_in: false` is probed again every 5 minutes, even when its version has not changed, so a sign-in in the machine shell shows without an agent restart; no agent's probe spends a model call, but each starts the agent's CLI, so a signed-out agent is not started every minute as a missing one is.
- How the agent fills `agents`: it asks Claude at start and when `claude --version` changes (checked hourly): on its own thread it runs `claude -p --input-format stream-json --output-format stream-json --verbose` in its state folder, with `WM_BRIDGED=1` and without `ANTHROPIC_API_KEY` unless `claude_api_key` is set, writes one `initialize`, reads the answer and ends the process group within 20 s. No prompt is sent, so no conversation is written and no usage is spent. The list is the active account's, cached in `<state dir>/agents.json`; a probe that fails keeps the last list, and while there is none the agent asks again every minute. The beat carries `agents` when it is not empty and differs from the last value core accepted. Every model has a non-empty string `value`, a string `label` (the `value` when Claude gives no name) and a list of strings `efforts`; a model without a `value` is left out. `signed_in` says whether Claude reported an account; the account's email and organization are dropped. The agent checks a start or resume against its own list too: any other model is refused as `unknown_model`, an effort outside the model's `efforts` (any of Tether's levels when it has none) as `bad_effort`, and every start as `models_unknown` before the first answer.
- A snapshot of `null` means tmux could not be read. Core never reconciles anything from it.
- `power` is `{lid, sleep_disabled, dark_wake}` from `ioreg -n IOPMrootDomain`: `lid` is `open`, `closed` or null on a Mac without one, `sleep_disabled` is the system `SleepDisabled` flag, and `dark_wake` is true when the beat runs in a dark wake (no graphics capability). `null` means ioreg failed; an agent before this field leaves it out, and core keeps the last value.
- `prs` carries each live session's pull request, as `{"<session id>": value}`, only for the sessions whose value changed since the last beat core accepted; it is left out when nothing changed. Every 2 minutes the agent reads, with the owner's signed-in `gh`, the newest pull request from this repository (not from a fork) whose head is the branch checked out in the folder of each pane it owns (`gh pr list --head <branch> --state all`). The value is `{number, url, state, checks, conflict, review}`: `state` is `open`, `draft`, `merged` or `closed`; `checks` is `failing`, `pending`, `passing` or `none`; `conflict` is a boolean (while GitHub still computes it, the last answer it gave stands); `review` is `approved`, `changes_requested`, `required` or `none`; `url` is `https://` and at most 300 characters. `null` means the branch has no pull request, and is also sent for a session on `main`, `master`, `develop`, `dev` or the repository's default branch (`origin/HEAD`), whose pull request is the project's release, not the session's work. A session whose folder is not a repository, sits on a detached HEAD, or whose lookup failed is left out, so its last value stands. Without `gh`, or signed out of it for github.com (`gh auth status --hostname github.com`, checked at most every 10 minutes), the agent sends no `prs`. Core skips an entry it cannot read on its own and never fails the beat for it. No title, body, comment or check log is read into the value.
- A heartbeat that core does not receive in time marks the Mac offline in the panel, or asleep when it went silent after a beat with the lid closed and sleep allowed; a beat from a dark wake reads asleep even while it is fresh.

### Commands

The panel does not call the agent. It queues a command in core, and the agent claims it with a long-poll (`wait` is at most 25 seconds; an answer that comes back at once is not repeated faster than once a second). A command is claimed once and answered once.

| Type | Does |
|---|---|
| `start` | Start a session in a folder: new, a fork of another, or a scheduled run, optionally in a git worktree |
| `resume` | Continue a conversation from its transcript |
| `stop` | End a session |
| `switch_account` | `cswap switch <n>` |
| `list_dir` | List the folders under a path inside the configured roots |
| `worktree_remove` | Remove a session's git worktree, refusing one with changes |

Every `start` and `resume` carries `agent` (a name the Mac reports; a request that leaves it out is 400, except a fork, which takes its source's) and, when the owner chose one, `account` (an account `id` of that agent from 1). A `start` carries `agent_session_id` only for an agent whose `capabilities.chosen_session_id` is true (Claude: a UUID core mints, or the `resume_from`); for any other agent core sends none, the row has none until `agent.identified` brings the agent's own id, and `resume_from` names the conversation to continue (a UUID for Claude, else an id matching `^[A-Za-z0-9_.:][A-Za-z0-9_.:-]{0,127}$`, so none starts with a dash). A `resume` carries the row's `agent_session_id` when it has one. Core refuses a request body that names `switch_to`, and the agent refuses a command that does (`unknown field 'switch_to'`). A session with an `account` runs `cswap run <account> --share-history -- claude -p ...` and stays on that account; one without runs plain `claude -p` on the Mac's active account and follows a `cswap switch` (`switch_account`). The agent never switches the Mac's account for a start or resume. A start or resume result's `data.account` is the session's `account`, or null for a session that follows the active account; core sets the session row's `account` to it exactly, null included. A resume of a pinned session carries the row's `account` unless the request unpins it (`"account": null`) or names another; a resume that keeps the pin is not checked against the Mac's accounts again, and the agent refuses it at start when the account is gone. Every session's `claude -p` gets `--allow-dangerously-skip-permissions` unless `full` is in the Mac's `forbidden_modes`: the flag only makes `full` available, so a live switch to it works. `--effort` goes only to a model with effort levels of its own. An agent that gets a command without `agent`, or for an agent it does not run, refuses it (`missing_agent`, `unknown_agent`). A fork's `start` carries `fork_from`, the source's Claude session id, and a fork from a chosen message also `fork_at`, the `uuid` of that prompt's transcript line: identifiers, never the text. `fork_at` comes only with `fork_from`. Core queues a `start` with `fork_at` only for an agent of 0.8.0 or later, and refuses the fork otherwise with "<machine> runs agent <version>; update it to 0.8.0 first", so an older agent never starts a whole copy instead. Core also refuses `fork_at` (400 `fork_at_unsupported`) for an agent whose entry does not have `capabilities.fork_at`.

What the other args hold depends on the agent, and the agent turns them into its own protocol ([Agents](agent-clis.md)):

| Arg | Claude | Codex | ACP agents |
|---|---|---|---|
| `agent_session_id` | A start: a UUID core mints, or the `resume_from`. A resume: the row's | A start: none. A resume: the row's, the thread id `agent.identified` brought | As Codex: the id the agent picked |
| `resume_from`, `fork_from` | A UUID | A thread id | An id of the shape `^[A-Za-z0-9_.:][A-Za-z0-9_.:-]{0,127}$` |
| `fork_at` | The `uuid` of a prompt's transcript line | Not offered | Not offered |
| `account` | A cswap account number | The position of a `CODEX_HOME` in `codex_homes`, from 1 | Not offered: an ACP agent reports no accounts, so any `account` is 400 `unknown_account` |
| What the agent runs | `claude -p ... --session-id <id>`; a resume `--resume <id>`; a fork `--resume <id> --fork-session --session-id <new>`; a fork with `fork_at` runs `--resume <id>` on a copy of the transcript the agent cuts | `thread/start`; `thread/resume`; `thread/fork` | `session/new`; `session/load` (`session/resume` for an agent without `loadSession`); `session/fork` |

A `stop` carries `session_id`, and for Continue on the Mac also `handoff: {agent, agent_session_id, cwd, account?}`: ids and a folder only, `account` only when the session is pinned. A `resume` of an external session that is still live (Continue in panel while it is idle) carries `stop_external: {agent_pid, agent_pid_start}`, the hand-started process the agent stops before it resumes. Its result's `data.external_stopped` (bool) comes on every outcome: true once that process is gone, false when it was not stopped. A `failed` result without `external_stopped: true`, such a resume that expires unclaimed, or one that gets no result in time and whose pane two non-null snapshots in a row then leave out while the row is still `starting`, puts the row back as that process's live `external` row: `state` `idle` (the state core took the resume in, so a retry is taken), the pid and pid start from `stop_external`, the current generation kept, no end, `core.continue_failed {generation, command_id}` recorded and a `command_not_done` notice written. The timeout alone decides nothing, because the resume may have run while core was down: a heartbeat that lists its pane at the new generation, before or after the timeout, moves the row to `running`, and it stays a platform row. A `failed` result with `external_stopped: true` ends the row `start_failed`, as any failed resume.

Owner text (a start's prompt, a resume's message) reaches Claude as one JSON string inside its protocol, written by the runtime right after its `initialize` request; it is never an argv item, a tmux argument or shell input. The agent answers with `POST .../result` and `{status, detail, data}`, where `status` is `done` or `failed`. A result that core refuses with a 5xx is retried for 120 seconds.

Two args move a conversation between the panel and the Mac ([sessions](../sessions.md)); the agent checks both before it acts and fails a command whose args are malformed:

- **`resume` with `stop_external: {agent_pid, agent_pid_start}`** (Continue in panel). Inside the session's lock, before the pane opens, the agent stops the hand-started `claude`: SIGINT at once, SIGTERM at 5 s, SIGKILL at 15 s, and it gives up at 17 s. Before each signal it checks that the pid still runs a `claude` that started at `agent_pid_start`; a pid that is gone or now runs another process counts as stopped and is never signalled. While the hook's waiting markers show a dialog for that pid it signals nothing. A failed stop fails the resume with "the session in the terminal did not stop" or "a dialog is open in the terminal", and nothing starts. The result's `data.external_stopped` says on every outcome whether the hand-started process is gone: true once it is (stopped here, or gone or reused before), also when the headless start fails after that; false when it was not stopped. After a resume whose `external_stopped` is false the agent lists `GET /api/machine/external-sessions` again on its next beat and tracks that pid at the generation core lists.
- **`stop` with `handoff: {agent, agent_session_id, cwd, account?}`** (Continue on the Mac): ids and an absolute folder, never owner text. Once the pane is seen dead the agent stages the handoff record `{session_id, agent, agent_session_id, cwd, account, at}`, before it marks the pane stopped, and the pane monitor publishes it as `<state>/handoffs/<session id>.json` once core acknowledged that generation's `wm.ended`: the next run of the conversation then finds the row ended and attaches to it. With no pane left the record is written at once, and core ends the row `handed_off` when the snapshot or the boot rule finds it gone; a stop that gives up writes none. The record goes when `tether continue` hands over to `claude`, when core answers a registration of that session with `attached: true`, when a `start` or `resume` of that session opens its pane (one that fails first keeps it), and 7 days after `at`. [`tether continue`](cli.md#tether-continue) reads it.

Core decides a command's fate from the clock:

| Situation | Outcome |
|---|---|
| Not claimed within 60 s | `expired` ("machine unreachable") |
| Claimed, no result within 90 s (`start`, `resume`, `stop`, `switch_account`), 60 s (`worktree_remove`) or 15 s (`list_dir`) | `failed` |
| A result arrives after that | Stored, and changes nothing |
| A `stop` still pending when its session ends | `expired` ("the session ended"), with no notice |

There is no re-offer and no attempt count.

### External sessions

`POST /api/machine/sessions` takes `{origin: "external", cwd, agent_pid, agent_pid_start, agent_session_id}` and answers `{session_id, generation, attached}`. Core checks, in order:

1. A row of this Mac already registered for the same `(agent_pid, agent_pid_start)`: the same answer again.
2. A row whose Continue in panel stops that process (its resume's `stop_external` names it, and the resume is pending, claimed, or `done` within the last 5 minutes): that row, with the generation the process ran under, so its hooks are recorded and change nothing. No new row is made for a process being stopped. A failed or expired resume does not count: its row is the process's external row again and step 1 answers it.
3. The newest row of this Mac with the same `agent_session_id` that ended `handed_off`: it becomes an `external` row again with the next generation, the new pid, pid start and `cwd`, its end, markers, `prompted`, pane and archive cleared, and `core.attached {generation}` recorded. The answer has `attached: true`, again on a repeat of the same registration.
4. Otherwise a new `external` row with generation 0.

`GET /api/machine/external-sessions` answers `{sessions: [{session_id, generation, agent_pid, agent_pid_start}]}` for this Mac's live external rows. The agent writes that generation on the session's events.

`POST /api/machine/sessions/<id>/handoff` with body `{}` asks for Continue on the Mac as the owner's `POST /api/sessions/<id>/handoff` does, with the same answers ([sessions.md](../sessions.md#continue-on-the-mac-and-continue-in-panel)), for a session of the calling Mac only; any other session is 404. `GET` on the same path answers `{state, end_reason, handoff_pending, stopping}` of that session, as the detail route computes them, for a session of the calling Mac only (404 otherwise).

### Events

`tether hook <event>` writes one spool line per Claude Code event of an external session. The runtime writes one spool line per `agent.*` event of a platform session (see [Agent events](#agent-events)). The forwarder sends the lines in order, in batches of at most 100 events or 512 KiB, to `POST /api/machine/events` as `{"events": [...]}`. Core deduplicates by `event_id`. A batch that core refuses with 400, 404, 409, 413 or 422 is retried one event at a time, and only an event core refuses alone is dropped. Any other failure leaves the spool untouched and is retried.

### Agent events

A conversation id an `agent.*` event carries, in its envelope's `agent_session_id` or in `agent.identified`'s field of that name, is a UUID for `claude` and otherwise matches `^[A-Za-z0-9_.:][A-Za-z0-9_.:-]{0,127}$` (no leading dash); `agent.identified` is checked against the agent it names, any other event against the session's agent. An id that fails makes the event unreadable: core rejects it and changes no row. A hook record's id is not checked here.

The runtime turns each platform session's protocol lines into these events. Their ids are `uuid5(EVENT_NAMESPACE, "<session>-<generation>-<bridge seq>-<n>")`, `n` the event's index among those one line produced, so a replay after an agent restart writes the same ids and core counts the copies as duplicates. A line that can open a turn (`assistant`, `user`, a `can_use_tool` request, a `result`) has `agent.turn_started` at index 0 when it opens one, and starts its other events at index 1 either way, so a replay that leaves the opener out reuses no id for another type. A `system` `init` never opens a turn and starts its events at index 1 too; it sends `agent.mode` before `agent.model`. A model id that `init` reports before the adapter has Claude's models table waits for the `initialize` answer, and its `agent.model`, if the model changed, goes out with that answer. An event a frame makes without a line (a `prompt` frame's `agent.turn_started`, a decide's `agent.resolved`) has a random id; a start's own prompt's `agent.turn_started` goes out with Claude's answer to `initialize`, right after `agent.identified`, and has that line's id.

| Type | Fields | Sent when |
|---|---|---|
| `agent.identified` | `agent`, `agent_session_id`, `model`, `effort`, `mode`, `capabilities`, `agent_version` | Claude answered `initialize`; Codex answered `thread/start`, `thread/resume` or `thread/fork`, with the thread id; an ACP agent answered `session/new`, `session/load`, `session/resume` or `session/fork` and the mode, model and effort it was set to, with the session id it picked; `mode` is Tether's name; its `agent_session_id` is the row's conversation id, of the agent's shape (see below) |
| `agent.turn_started` | `turn_id` | A prompt was written (a start's own prompt: once Claude answered `initialize`), or Claude opened a turn itself, or a queued prompt's turn began: a turn line (`assistant`, `user`, a `can_use_tool` request or a `result`) came with no turn open. Codex: one per `turn/started`, so a steer opens no turn. An ACP agent: `session/prompt` was written, the held prompt's included |
| `agent.approval` | `request_id`, `kind` (`tool`, `edit`, `command`, `plan`), `tool_name`, `call_key`, `options` | Claude asked to use a tool (`can_use_tool`); `options` are decisions from `allow`, `allow_always` (only when Claude offered permission suggestions) and `deny`. Codex: a command (`kind` `command`) or a file change (`edit`) asked about, with the decisions its `availableDecisions` lists (`allow` for `accept`, `allow_always` for `accept` or `acceptForSession`, always sent as `acceptForSession`), `deny` always, and all three when it lists none. An ACP agent sent `session/request_permission`: `kind` `edit` for an `edit` tool call, `command` for `execute`, else `tool`; `tool_name` the call's title cut to 64 characters, or the ACP kind for a command or a title that is one of the call's inputs; `options` from the offered option kinds (`allow_once`, `allow_always`, `reject_once` or `reject_always`) |
| `agent.question` | `request_id`, `questions` (`question`, `header`, `options` as labels, `multi`) | Claude asked an `AskUserQuestion`; Codex sent `item/tool/requestUserInput` (in its plan mode) |
| `agent.resolved` | `request_id`, `decision` | A request was answered, withdrawn or cancelled by the turn's end (`cancelled`) |
| `agent.turn_ended` | `turn_id`, `status` (`completed`, `interrupted`, `failed`), `error_class` (`limit`, `auth`, `transient`, `fatal`), `resets_at` | Claude wrote its `result`; Codex sent `turn/completed`, a failed turn's class from its `codexErrorInfo` where that names one, else from its message, and a limit's `resets_at` the reached window's. An ACP agent answered `session/prompt`: `end_turn` is `completed`, `cancelled` (or any answer after an interrupt) `interrupted`, another reason `failed` with `fatal`, and an error answer `failed` with the class of its message |
| `agent.mode`, `agent.model` | `mode`; `model` and `effort` | Claude's `init` or `status` message reports a mode or model other than the last one reported, or Claude accepted a mode or model change; `model` is the catalog value (`opus`), never the resolved id Claude reports. An ACP agent answered a `session/set_config_option`, or sent a `config_option_update` or `current_mode_update` that changed its mode or model |
| `agent.usage` | `windows`: `{kind, used_percent, resets_at}` for `five_hour` and `seven_day`, `used_percent` an integer from 0 to 100, `resets_at` Unix seconds or null | Claude answered `get_usage` (asked once after `initialize`) or wrote a `rate_limit_event`; Codex answered `account/rateLimits/read` (asked once after `initialize`) or sent `account/rateLimits/updated`, a window of 300 minutes `five_hour` and one of 10080 `seven_day`; and a window changed since the last `agent.usage`. Core writes it to the session's account of the session's agent |

A request id is Claude's own and never reused in a session. Codex's is `<turn id>/<item id>/<n>`, `n` counting the requests of one item from 1, since Codex's JSON-RPC ids start again in a resumed process. An ACP agent's is `<toolCallId>/<JSON-RPC id of the request>`. The session ends through the pane monitor's `wm.ended`, as every session does.

Core applies an event to the session's row by its type:

| Type | Core's effect |
|---|---|
| `agent.identified` | Removes the `startup` marker; the session is `running` when a prompt was given, else `idle`. Stores `agent`, `model`, `effort`, the mode as `permission_mode` and `capabilities` when the event carries them, and `agent_session_id`. An `agent` outside `^[a-z][a-z0-9-]{0,31}$`, or a mode that is not one of Tether's six names, makes the event unreadable |
| `agent.turn_started` | `running`; every marker except the `startup` one and the last error are cleared |
| `agent.approval` | A `permission` marker keyed by `request_id`, with `tool_name` and the `options` that are strings, a needs-input notice, and the session is `needs_input`; a second event for a `request_id` whose marker is open changes nothing |
| `agent.question` | A `question` marker with the questions, a needs-input notice, and `needs_input`; the same dedupe |
| `agent.resolved` | Removes the open marker with that `request_id` and the session is `running`; for a `request_id` with no open marker, nothing |
| `agent.turn_ended` | Clears every marker and the session is `idle`. A `failed` turn of class `limit` stores the last error `usage_limit` and writes the silent paused notice; any other failed class is stored as the last error and, for a platform session, writes the failed notice (class `auth` reads as an authentication failure, the others as unknown) |
| `agent.mode`, `agent.model` | Store `permission_mode`, or `model` and, when it has one, `effort`; the state and the markers stay |
| `agent.usage` | Writes the windows into the usage of the session's account of the session's agent, in the shape the heartbeat uses: its pinned account, else the agent's active account on that Mac; no other agent's account changes. The state stays and the event is no activity |

Order rules every adapter keeps, so core's state machine can trust them:

- One turn at a time: `agent.turn_started` comes before any approval or question of its turn, and `agent.turn_ended` after them.
- A turn's end closes every marker it opened, so a late button never answers a dead request; each request gets one `agent.resolved`, with `cancelled` for one the turn's end or an interrupt closed.
- A `request_id` is never reused in a session.
- The session ends through `wm.ended`; there is no `agent.exited`.

An event whose generation is not the session's, or that comes after the session ended, is recorded and changes nothing. Core treats a type as a hook record only when it starts with neither `wm.`, `agent.` nor `core.`; the hook records of an `external` session are the only ones left, with rules of their own.

### Capabilities

An agent's `capabilities` is a map from flags to booleans. `agent.identified` carries it for the session, and the heartbeat's `agents` entry carries it for the Mac; the fronts read the flags instead of the agent's name.

| Flag | Means | Claude | Codex | Hermes | agy | OpenCode |
|---|---|---|---|---|---|---|
| `live_mode` | A running session changes its mode | yes | yes | yes | yes | no (start only) |
| `live_model` | A running session changes its model | yes | yes | yes | yes | yes |
| `live_effort` | A running session changes its effort | no | yes | yes | yes | yes |
| `questions` | The agent asks questions (`agent.question`) | yes | yes | no | no | no |
| `plan_mode` | Tether's `plan` mode is offered | yes | yes | no | yes | yes |
| `resume` | A conversation is reopened by its id | yes | yes | yes | yes | yes |
| `fork` | A conversation is copied to a new one | yes | yes | yes | yes | yes |
| `fork_at` | The copy is cut at a chosen prompt | yes | no | no | no | no |
| `chosen_session_id` | Tether picks the conversation id of a start | yes | no | no | no | no |
| `gates_commands` | The agent asks before shell commands | yes | yes | no | yes | yes |
| `usage_windows` | The agent reports its 5-hour and 7-day usage | yes | yes | no | no | no |
| `slash_commands` | The agent lists slash commands for the composer | yes | no | yes | no | yes |
| `continue_on_mac` | `tether continue` reopens the conversation in a terminal | yes | yes | yes | yes | yes |

- Claude's and Codex's columns are the adapters' own tables. An ACP agent's flags come from its profile and from what the agent offers: `live_mode` needs a mode option and no permission file (OpenCode reads its permissions at start), `live_model` and `live_effort` the options of category `model` and `thought_level`, `resume` `loadSession` or a session `resume`, `fork` a session `fork`; `plan_mode`, `gates_commands`, `slash_commands` and `continue_on_mac` are the profile's (`continue_on_mac` holds when the profile has a command that reopens a session). The Hermes, agy and OpenCode columns hold for the versions in [Agents](agent-clis.md); an ACP agent not yet probed offers nothing live and no resume or fork.
- `gates_commands: false` means the agent runs shell commands without asking in every mode. The fronts say so where the mode is chosen: in New session, on the session, in the composer's mode menu and in the Telegram start.
- `continue_on_mac` is `codex resume <thread id>` for Codex, `claude --resume <id>` for Claude, and the profile's command for an ACP agent (`hermes --resume <id>`, `agy --conversation <id>`, `opencode --session <id>`).

## The spool

The spool is a folder of files the hook, `tether ask`, `tether report` and `tether meta` write and the forwarder reads. Its location is in [configuration](configuration.md); `WM_SPOOL` overrides it.

- **Day files** `<UTC date>.jsonl`. Each line is one JSON record written with a single `write()` on an append-only descriptor, so lines from concurrent hooks never interleave.
- **Record** `{v: 1, event_id, at, type, agent_session_id, cwd, agent_pid, agent_pid_start, wm_session_id, session_id, generation, fields}` from the hook and the session commands. `type` is a Claude Code hook event (`SessionStart`, `UserPromptSubmit`, `PermissionRequest`, `PermissionDenied`, `PostToolUse`, `PostToolUseFailure`, `Elicitation`, `ElicitationResult`, `Notification`, `Stop`, `StopFailure`, `SessionEnd`, and `PreToolUse` for `AskUserQuestion` only), `wm.ask`, `wm.report` or `wm.meta` from the session commands, or `wm.ended` and `wm.startup_timeout`, which the agent writes itself. `fields` holds only allowlisted values: for example the tool name, a hash of the call (`call_key`), the question and option labels of an `AskUserQuestion`, never the tool input or output. A `SessionStart` record also carries `runs_in` (`terminal`, `desktop`, `ide` or null), the app that runs the session, read from `CLAUDE_CODE_ENTRYPOINT` ([Claude Code facts](claude-code.md#hooks)). The forwarder sends an external session's records, and the agent's pid-gone `wm.ended` for it, with the generation core answered when the agent registered it or listed it in `GET /api/machine/external-sessions`.
- **Agent record** `{v: 1, event_id, at, type, session_id, generation, agent_session_id, fields}` from the runtime, with an `agent.*` type and the fields of [Agent events](#agent-events).
- **Blobs** `<event_id>.json`: the body of a `wm.report`, referenced by name from its record and deleted once forwarded.
- **Waiting markers** `<agent_pid>.waiting.<kind>.<key>.<nonce>`, where `kind` is `permission`, `question` or `notify`. A marker exists while a dialog of an external session is open. The fast-path hook script starts no Python for a `PostToolUse` event unless its Claude Code process has a marker.
- **Offsets** `offsets.json` records, per day file, how many bytes core has accepted. It moves only after a 2xx for the events it covers and is replaced atomically, so a crash resends a batch and never loses one.
- **Pruning** Day files before yesterday (UTC) that are fully forwarded are deleted.

## The bridge socket

A platform session's pane runs `python -I -m wm_agent.bridge <spec>`. The bridge reads and deletes the 0600 launch spec `{argv, cwd, env, session_id, unset}`, starts the spec's argv as its child with pipes (`claude -p --input-format stream-json --output-format stream-json --verbose --replay-user-messages --permission-prompt-tool stdio` for Claude, `codex app-server` for Codex, `<agent> acp` for an ACP agent), and serves the child's stdio on `<state>/b/<session id>.sock`: folder 0700, socket 0600, one client at a time (a second client is dropped). The bridge sends without blocking: a client that takes no byte of its pending output for 10 s is dropped, and a client that holds more than 4 MiB it has not finished (a line without its end, stdin bytes the child has not taken) is dropped too, as is one that falls so far behind that the replay window drops a line it was not yet sent; each replays from its acknowledgement on reconnect. A `write` whose text holds a line break is ignored, like any other message the bridge does not understand. A session whose socket path would reach macOS's 104-byte limit is refused before tmux runs (`socket_path_too_long`). The child's stderr goes to the pane, never through the socket. The bridge moves lines and knows one thing of the protocols: the ids of the answers a client writes.

The wire is JSON lines.

| Direction | Message | Means |
|---|---|---|
| bridge to client | `{"hello": {child_pid, child_start, next_seq, answered}}` | First on every connect; `answered` lists the ids, at most 1024, of the answers a client wrote whose request may still be replayed: a `control_response` line's request id, a JSON-RPC response's `id` (a line with `id` and `result` or `error` and no `method`) as JSON |
| bridge to client | `{"seq": n, "line": "..."}` | One line the child wrote, numbered from 1 |
| bridge to client | `{"gap": {"lost_through": n}}` | Unacknowledged lines up to `n` were lost: the window overflowed, or a line is longer than 8 MiB less 64 bytes |
| bridge to client | `{"exit": {status, signal}}` | The child exited |
| client to bridge | `{"write": "..."}` | One line for the child's stdin |
| client to bridge | `{"ack": n}` | Every line up to `n` is safe in the spool |
| client to bridge | `{"close": true}` | Close the child's stdin; SIGTERM at 5 s and SIGKILL at 15 s if it is still there |

The bridge keeps the lines the client has not acknowledged, up to 8 MiB (each line counts 64 bytes more than its text), and replays them in order after the `hello` of the next connect, one line at a time as the socket takes them; on overflow it keeps the newest and sends `gap`. The runtime acknowledges a line only after the spool append of its events returned, and holds back the last line, every line of a running turn from its first, every line before a request the agent waits on, and every line until the agent answered `initialize`; once the agent exited, it acknowledges everything. So a runtime that starts again sees the turn that runs, and the replay ends at the `hello`'s `next_seq - 1`. After every connect the runtime sends its acknowledged position again, as an ack in flight when a connection dropped is lost. Lines for the child are written only after the connection's `hello` has been read. A spool append that fails makes the runtime rebuild the session's adapter and read the replay again from the last acknowledged line; an answer the old adapter made that is not written yet still goes out, and the new adapter counts its request as answered. The bridge keeps, in memory only, the id of each answer a client writes (Claude's `control_response`, a JSON-RPC response to Codex or an ACP agent), with the last line the child had written then; an id goes once that line is acknowledged or lost, and at most 1024 are kept. The adapter neither holds nor answers again a replayed request the `hello` names: an answer is never written twice, and a request the owner answered before a restart does not wait again. After the child exits, the bridge stays until its last line is acknowledged, at most 60 s (a child that leaves no unacknowledged line ends it at once), then exits with the child's status, so the pane's pid and dead status stay the session's identity and end.

## Agent socket

The agent opens one websocket to the panel at `wss://<host>/ws/agent` (`ws://127.0.0.1:<port>` for a local stack), derived from the server saved by `pair`. The socket carries the owner's prompts, decisions and interrupts for platform sessions, the chat, read queries and attachment uploads. The agent's loops never wait for it: a socket that is down costs the live view and the owner's input to running sessions, never a session or an event.

Core is not on this path. The panel authenticates the socket with the `X-WM-Machine-Token` header by calling core's `GET /api/machine/whoami`, then routes every frame by the machine id that call returned, never by a field of the frame. A socket without a valid token is closed with code 1008. The panel calls `whoami` once more after it registers the socket, so a machine removed during the handshake has its socket closed with 1008 as well: the second call is refused (401 or 403) or names another machine. A core that does not answer that second call, or answers it with any other error, leaves the socket open.

All frames are JSON text objects with a string field `t` that names the kind. Unknown kinds and malformed frames are dropped. Frame contents are never logged.

### Connection

| Setting | Value |
|---|---|
| Open and close timeout | 10 s and 5 s |
| Reconnect | Exponential from 1 s, doubled each time to a cap of 30 s, each delay multiplied by a random 0.75 to 1.0; a connection that lasted 30 s resets the ladder |
| Largest frame the agent accepts | 1 MiB (the websocket client's default); the panel keeps its own frames well below |
| Control backlog | At most 512 control frames (acks, upload answers) wait for the socket; the oldest is dropped |
| Reliable backlog | At most 4 frames; a producer waits for room, so the chat falls behind instead of losing items |

Chat, history and query answers are lossless: they go through the reliable queue.

### Panel to agent

| `t` | Fields | Does |
|---|---|---|
| `prompt` | `session`, `text`, `ack` | The owner's next prompt: `text` goes to Claude as one JSON string, at most 256 KiB of UTF-8; to Codex as `turn/start`, or as `turn/steer` into the turn that runs; to an ACP agent as `session/prompt`, or held as the next turn while one runs (`queued`) |
| `decide` | `session`, `request_id`, `decision` or `answers`, `ack` | Answers an open request of the agent: `decision` is `allow`, `allow_always` or `deny`; `answers` is `{<question>: <answer>}` for a question, as core's answer route returned it ([Answering a request](#answering-a-request)) |
| `interrupt` | `session`, `ack` | Interrupts the turn that runs; acked ok when none runs. An ACP agent gets `session/cancel`, and every open request of it is answered `cancelled` |
| `mode` | `session`, `mode`, `ack` | Changes the running session's permission mode (Tether's name); acked once Claude answered, or the ACP agent answered its `session/set_config_option` (OpenCode: `start_only`, nothing written) |
| `model` | `session`, `model`, optional `effort`, `ack` | Changes the running session's model (a `value` of the Mac's `agents`) and, for an agent with `capabilities.live_effort`, its effort, one of that model's `efforts`; acked once Claude or the ACP agent answered (the model's `session/set_config_option`, then the effort's), at once by Codex. Codex keeps the effort for the same model without one and takes the new model's default for another; Claude refuses an effort (`bad_effort`) |
| `chat-attach` | `session`, `viewer`, `since`, `cwd`, `agent_session_id`, optional `agent`, `account` (the panel sends both, read from core's session row) | Start streaming the conversation to `viewer` as chat items, from the `since` the viewer got last, or null; `agent_session_id` is null while the session has none. `agent` is the session's agent and `account` its account id (from 1) or null; without `agent` the agent takes the one its session map names, else Claude. A Codex session that no process runs is read in its account's `CODEX_HOME`, an ACP agent's in `cwd` |
| `chat-detach` | `session`, `viewer` | Stop |
| `history-list` | `viewer` | List this Mac's past conversations |
| `query` | `id`, `op`, `session`, `cwd`, `args` | A read-only question about a session's folder. `op` is `commands`, `files`, `changes` or `diff` |
| `upload-begin` | `id`, `session`, `name`, `size` | Start an attachment upload |
| `upload-chunk` | `id`, `seq`, `b64` | The next chunk, base64, in sequence from 0 |
| `upload-end` | `id`, `ack` | Finish; the file is renamed into place |
| `shell-open` | `viewer`, `cols`, `rows` | Opens or reattaches the machine's shell for `viewer`. A different current viewer is told `taken` first |
| `shell-in` | `viewer`, `data` | `data` (a string, at most 64 Ki characters) goes to the pty as UTF-8 |
| `shell-resize` | `viewer`, `cols`, `rows` | Resizes the pty |
| `shell-close` | `viewer`, `linger` | Detaches. `linger: true` keeps the session for the grace; `false` kills it now |

`session` is the decimal core session id as a string. A `prompt`, `decide`, `interrupt`, `mode` or `model` for a session the agent's runtime does not run (an external session, an unknown id, a session that ended) is acked `not_mapped`, and so is an upload for one. Until the agent has greeted (Claude has answered a start's `initialize`, Codex its `thread/start`, `thread/resume` or `thread/fork`, an ACP agent has opened its session and set its mode, model and effort), a `prompt` is acked `busy`: the start's own prompt goes first. A `prompt` during a turn, or while an earlier queued prompt has not begun its turn, is acked `ok` with `queued: true` for Claude and for an ACP agent: the adapter holds it until the turn ends and runs it as a turn of its own, whose `agent.turn_started` comes with its first turn line (Claude) or when it is sent (ACP); an ACP agent holds one, and another while it waits is `busy`. Codex steers it into the running turn instead (`steered: true`), and runs it as the next turn when Codex refuses the steer. While the runtime is not connected to the session's bridge, or has not read the whole replay after an agent restart, a `prompt`, `decide`, `interrupt`, `mode` or `model` is acked `busy` and changes nothing. Otherwise an `ok` ack goes out only once the line it made reached the bridge; a line still waiting when Claude exits or the pane goes is acked `stale` instead. A `mode` or `model` writes `set_permission_mode` or `set_model` and is acked once Claude answered: `ok`, then `agent.mode` or `agent.model`, or `refused` when Claude answered with an error. One Claude has not answered when it exits, when the pane goes, or when the runtime makes the session's adapter again, is acked `stale`. `viewer` is an opaque string of at most 128 characters that names one browser tab; replies carry it back so the panel can address one tab.

### Agent to panel

| `t` | Fields | Meaning |
|---|---|---|
| `ack` | `ack`, `ok`, optional `reason`, `path`, `queued`, `steered`, `next_turn` | The answer to a `prompt`, `decide`, `interrupt`, `mode`, `model` or `upload-end`; `queued: true` on a prompt that waits for the running turn to end (an ACP agent's session holds one such prompt: another while it waits is `busy`, and the held one is dropped when the agent exits or an interrupt comes). Codex: `steered: true` on a prompt that went into the running turn (`turn/steer`), `steered: false` on one Codex refused to steer, which runs as the next turn; `next_turn` on a `mode` or `model`, true when it takes effect with the next turn because one runs |
| `chat` | `session`, `viewer`, `items`, optional `facts`, `since`, `replay_done`, `reset` | Chat item updates ([Chat items](chat-items.md)). `facts` holds only the facts that changed, null for one cleared. `since` is an object of stream keys to positions, on a frame made from a history read. `replay_done: true` ends the replay of a `chat-attach`. `reset: true` comes on the first frame of a history read whose items replace all the viewer holds ([ACP agents](#acp-history)): the browser drops its items and facts before it takes the frame. A frame holds at most 256 KiB; a larger item goes alone |
| `history` | `viewer`, `items` | At most 50 conversations, newest first, each `{agent, agent_session_id, cwd, title, last_at, account}`: `agent` is `claude` or `codex`; `account` is null for Claude (a transcript does not say) and, for a Codex thread, the id (from 1) of the `CODEX_HOME` it was found in, so a resume reopens it there. The panel hands the browser at most 50 of them, each rebuilt as `{agent, agent_session_id, cwd, title, last_at, account?}`: `account` only when it is an integer |
| `answer` | `id`, `ok`, `data` or `reason` | The answer to a `query` |
| `shell-opened` | `viewer` | The client is attached |
| `shell-out` | `viewer`, `b64` | Pty bytes, at most 32 KiB raw |
| `shell-closed` | `viewer`, `reason` | `taken`, `idle`, `exited`, `closed` (killed on request), `failed` (tmux refused), `disabled` (`machine_shell = false` on this Mac) |

### Refusal reasons

An `ack` or `answer` with `ok: false` carries a short `reason` code. Shell frames are never acked: a malformed one (a `viewer` that is not a string of 1 to 128 characters, a dimension that is not an integer from 1 to 1000, `data` that is not a string or is over 64 Ki characters, a `linger` that is not a boolean) is dropped, and so is one from a viewer that is not the current one. Keys the pty has not taken yet are held up to 1 MiB; a `shell-in` past that is dropped. At most 64 shell frames wait for the agent's shell thread, a queued `shell-resize` giving way to a newer one; a frame past that is dropped.

| Frame | Reasons |
|---|---|
| `prompt` | `not_mapped`, `busy` (the agent has not greeted yet, the bridge is not connected, its replay is still being read, an ACP agent already holds a prompt, or a Codex turn has no id to steer yet or already holds a refused steer), `model_command` (Claude only: the text opens with `/model` or `/effort`, which Claude Code would save as the Mac's default), `too_long` (over 256 KiB), `bad_frame` (`text` is not a string), `stale` (the line never reached the agent: the session is stopping, or the agent exited or the pane went before it was written) |
| `decide` | `not_mapped`, `busy` (the bridge is not connected, or its replay is still being read), `stale` (the agent no longer holds that request, or the agent exited before the answer reached it), `bad_decision` (not one of the request's options, or answers to a request that is no question) |
| `interrupt` | `not_mapped`, `busy` (as for `decide`), `stale` (the session is stopping) |
| `mode` | `not_mapped`, `busy` (as for `prompt`), `bad_mode` (not one of Tether's six names, or one the session's agent does not keep), `start_only` (an agent that takes its mode only at the start, OpenCode; nothing is written), `forbidden` (in the Mac's `forbidden_modes`; nothing is written), `refused` (the agent answered with an error), `stale` (as for a line, or the agent never answered) |
| `model` | `not_mapped`, `busy` (as for `prompt`), `unknown_model` (not a `value` of the Mac's model list; nothing is written), `bad_effort` (an `effort` that is not one of the model's `efforts`, or one for an agent that changes no effort live; nothing is written), `refused`, `stale` (as for `mode`) |
| `query` | `unknown_op`, `bad_request`, `busy` (8 queries in flight), `outside_roots`, `no_folder`, `timeout`, `not_mapped` (`commands` for a session the runtime does not run) |
| upload | `not_mapped`, `bad_name`, `bad_sequence`, `too_large`, `quota`, `io` |

While a request is open, the runtime holds back the bridge acknowledgement of the line that asked it, so an agent restart gets that line replayed and the request is held again: the owner's answer still has somewhere to go. A replayed request whose tool result follows in the replay was answered before the restart and is let go. In `full` the adapter allows Claude's safety-check requests itself, except a call that needs a person's answer (`requires_user_interaction`) and a removal Claude flags for its target; see [Sessions](../sessions.md#modes).

### What each agent receives

The panel's frames are the same for every agent; the adapter writes the agent's own messages ([Agents](agent-clis.md), [Claude Code facts](claude-code.md)).

| Frame | Claude | Codex | ACP agents |
|---|---|---|---|
| `prompt` | A `user` message line; held while a turn runs | `turn/start`, or `turn/steer` into the running turn | `session/prompt`; held while a turn runs |
| `decide` | A `control_response` to the `can_use_tool` request | The decision, or the answers, as the answer to the server request | The `outcome` of the `session/request_permission` request; no questions |
| `interrupt` | `{subtype: "interrupt"}` | `turn/interrupt` | `session/cancel`; open requests are answered `cancelled` |
| `mode` | `set_permission_mode`; live | The next `turn/start` carries the policy, the sandbox and the collaboration mode | `session/set_config_option` for the mode option; OpenCode: `start_only` |
| `model` | `set_model`; no effort | The next `turn/start` carries the model and the effort | `session/set_config_option` for the model option, then the effort's |

### Answering a request

An approval or a question waits in core as the session's one marker, and its `request_id` names the request in the agent. The owner answers in two steps, from the panel and from Telegram alike:

1. `POST /api/sessions/<id>/answers` with `{marker_id, generation}` and either `decision` (`allow`, `allow_always` or `deny`, one the marker offers) or `answers` (one `{picks, other}` per question, at most 4). Core removes the marker only while the session is `needs_input` in that generation with that marker as its only one, records `core.answered` (picks and which questions have free text, never the text) and answers `{request_id, decision}` or `{request_id, answers: {<question>: <text>}}`. The session is `running` from then on. A marker that is gone, an external session or a double tap is 409; a decision the marker does not offer, or an answer that does not fit the questions, is 400.
2. A `decide` frame with that `request_id` and `decision` or `answers`: from the browser's panel connection, or from Telegram through the panel's internal route. The agent's `ack` says whether it held the request: `ok`, or a reason from the table above.

An answer that the frame did not deliver is put back: `POST /api/sessions/<id>/answers/<marker_id>/reopen` with `{generation}` restores the marker and the `needs_input` state, and answers `{reopened}`, which is false when the session moved on since (any newer event, another marker or state). A refusal that says the frame itself was wrong (`bad_decision`, `too_long`, `bad_frame`, `model_command`) is answered as its own word by the panel; `stale` and `busy` are answered as themselves and `not_mapped` as `not_platform`; any other refusal reads "offline", because the frame did not provably do what it was sent for. Telegram reopens on every answer that did not land, and puts the buttons back when a second tap can cure the reason (`busy`, `rejected`, `offline`, `unreachable`, `core_unreachable`).

### Chat

A viewer attaches with `chat-attach`. The agent reads the history through the session's agent: Claude's transcript, Codex's thread ([Codex](#codex-history)), or an ACP agent's items ([ACP agents](#acp-history)). For Claude, the agent finds the conversation's transcript, which must lie under Claude Code's `projects` folder after resolving links and be a regular file, and replays it as chat items: from the positions in `since` for each file `since` names, otherwise from the file's last 200 lines. A read that starts inside an assistant message starts at the message's first line instead, since a text block's id counts the message's blocks from there; a user line or the `system` line that ends a turn bounds that search, so a resume at the end of a finished turn does not send its last message again. The search looks back at most 1 MiB, and its reads count towards the replay's budget; a message whose first line lies beyond that is read from where the read would start. One replay reads at most 1 MiB of each file and 4 MiB across all files; what it did not reach follows as ordinary frames, after the end of the replay, also while the session is live. The agent sends a replay at up to 1 MiB of frames per 0.25 s pass, so one large replay does not hold the other viewers' frames.

`since` maps a file key to the byte offset after the last whole line sent: `main:<id>` for a main transcript, `subagent:<agent id>` for a subagent's. The last frame of each transcript read carries the positions past every entry of that read, so a viewer that resumes from the last `since` it got misses nothing; when they do not fit beside that frame's items, they go in a frame of their own. A resume may send an item the viewer already has; it is the same item, with the same id. The browser treats `since` as opaque.

The agent feeds a main file's lines before its subagent files'. A subagent's lines belong to its call, the `toolUseId` of its meta file. A teammate's meta file has no `toolUseId`, only the `name` its `Agent` call gave it in `input.name`, so its call is the `Agent` call with that name. Teammates are paired with the calls of their name by time: each teammate, earliest first, takes the latest call of that name not yet taken that started at or before its file's first line. A teammate is never paired with a call made after its first line, also when its name has one call. Only one call and one teammate of a name, with either time missing, pair without a time. A teammate left without a call that way (no such call, a start time it shares with another, a nearest call tied with another, or no time) goes under a subagent run of its own, `run:<agent id>`. A subagent file read before its call (a new file the tail reaches before the main line that holds the call, or a resume that starts after the call) still goes under the call's id.

The replay reads a subagent file that `since` does not name only when it belongs to the lines replayed: its call is a `Task` or `Agent` call among the replayed main lines or among the lines of a subagent file the replay reads, or, when no call is known for it, the file was modified at or after the first replayed main line with a `timestamp`. On a resume (`since` names the main file), a tool result among the replayed lines also counts for its call. Any other subagent file is not read. It is read, from its last 200 lines, once it changes after the attach (checked about once a second) or once a later line, of the main file or of a subagent file, holds its call.

Every attach ends with one `chat` frame that carries `replay_done: true`, the replay's last or an empty one, also when the transcript is missing or empty. An attach the agent cannot serve (a session id that is not a UUID, a transcript outside the `projects` folder, a replay that fails) is answered with `{t: "chat", session, viewer, items: [], replay_done: true}` alone, and nothing follows. An attach whose `agent_session_id` is null gets that frame at once and stays: once the session names its transcript (the agent's session map, or the hooks of a session started by hand), its replay follows as ordinary frames, without a new attach. A transcript it names that the agent cannot serve ends that attachment, and nothing more follows.

The list the Task tools build (`tasks:<conversation>`) is the whole list of the conversation: a replay that starts inside a main file first reads that file's `TaskCreate` and `TaskUpdate` calls and results before its start, at most 4 MiB, and a main file that holds more than that before the start sends no Task list on that attach. A main file written again shorter is read again from its start, and the Task list is built again from it.

Then, each 0.25 seconds, the agent picks the source. While its runtime runs the session, the items come from the runtime, live, without `since`. The runtime's items are kept for a viewer from the moment its `chat-attach` arrives, and are sent after the transcript lines the agent still owes it: what the replay did not reach, read up to the size each file had at the replay. Once that is sent, the runtime's open requests (the `request_id` of each item that waits for an answer) and the facts it has published, as they stood when the `chat-attach` arrived, go out once, before the kept items, so a viewer that attaches after a request was asked still finds its item. Otherwise the agent tails the main file and the subagent files it follows, and follows a subagent file that appears after the attach from its first line. The tail stands still while the session is live, and goes on from there when the runtime lets the session go (it ends, or is handed off), so nothing is lost; the lines seen live come again with the same ids. On the pass a tailed session becomes live (an external session continued in the panel), the tail reads once more first. While the tail stands still, the agent reads the new `ai-title` and `custom-title` entries alone, of the main file it finds again each pass (a `/clear` makes a new one), so `facts.title` follows a live session. Facts go out when they differ from the last sent by either source, the runtime or the transcript. When the runtime lets the session go, the tail sends the lines of the live period again, which costs the bytes of that period once more; it sends their facts only once it has read them all, so a viewer never sees an older value on the way. When a viewer falls more than 4096 live updates behind, they are dropped, but for the latest `request_id` patch of each item, and the transcript, read from where the live view stood, brings them instead; the live updates wait until it has. A `/clear` makes a new main file; the agent then clears `fork_at` on the prompts of the old one. A reconnect clears every attachment: the panel asks each chat viewer to attach again, with the `since` it holds. A chat frame the panel cannot send closes that viewer with code 1013, and the browser resumes from its own `since`.

#### Codex history

For a Codex session `since` is `{"turns": <n>}`, the turns of the thread that had ended at the last read; a resume sends only the items of the turns after the first `n`, and a running turn is read again whole. An `n` past the thread's turns reads the thread whole. While the runtime runs the session, the agent asks the session's adapter for `thread/read` with turns on the session's own connection; its answer is the replay, and the runtime's items published before it are left out, as the read holds them. The runtime's open requests and facts as they stood at the answer go out once after it, then the live items. An update published between the moment Codex takes its read and its answer is left out with the rest, and each such item's own `item/completed` heals it. When the adapter does not answer within 10 s, and for a session no process runs, the agent reads the thread through a one-shot `codex app-server` in the session's account's `CODEX_HOME` (the first for none), at most 20 s, one at a time per Mac, off the chat loop. A thread no process runs does not change, so there is no tail. A read the adapter does not make (the session not settled, no thread id yet, a refusal, the agent exiting) falls back to the one-shot; a one-shot read that fails ends the replay with an empty frame without `since`. An attach before the thread id is known gets an empty replay at once, and the thread's items once the id appears. When a viewer falls more than 4096 live updates behind, the thread is read again from the viewer's `since`, after the read in flight when there is one.

#### ACP history

For an ACP agent's session (Hermes, agy, OpenCode) `since` is `{"updates:<stream>": <n>}`: the first `n` chat item updates its source made in its stream. While the runtime runs the session, the source is the session's adapter, which keeps each item it made since it began or adopted the process (the live items, and the replay of the `session/load` it opened the session with) and answers the read from them; its stream is the adapter's own token, which its item ids carry. A read from a `since` of the same stream sends one update per item that an update after the first `n` touched, holding the item whole as it stands, in the order they were first touched there; a viewer that took some of an item's updates live and resumes gets the item whole again, never a text twice. Past 4096 updates the adapter forgets which item each earlier position touched, so a read from before that sends every item. The runtime's items published before the answer are left out, as the read holds them; the runtime's open requests and facts follow it once, then the live items. While the runtime runs the session, only the adapter is asked: when it does not answer (the session not yet greeted or settled, an agent restart that is still replaying, the agent exiting, or no answer within 10 s) the agent asks it again after 1 s, and never runs a second process beside the live one. For a session no process runs, the agent runs a one-shot `<program> acp` (at most 20 s, one at a time per Mac, off the chat loop) with `initialize` and `session/load` of the conversation in the session's folder, and makes items of the `session/update` notifications the agent replays, before its answer and until it has been quiet for 0.3 s after it, so the title and the context size that follow the answer come too. Its stream is `load` and its ids `load:i<n>`: the same conversation read again gives the same ids. An agent whose `initialize` does not offer `loadSession` keeps no history Tether can read: the replay is one notice saying so. A failed one-shot read ends the replay with an empty frame without `since`, and the viewer keeps what it holds. A `since` of another stream names positions that mean nothing in the source's, and the items carry other ids: this happens when a viewer that watched a session live attaches again after it ended, when an agent restart makes the adapter again with a new token, and when a session viewed after it ended (stream `load`) is resumed. Then the whole conversation is read again (a one-shot reads it from the start at once), and the first frame of that read carries `reset: true`, so the browser drops the items and facts of the other stream and shows the conversation once. A resume uses `session/load` when the agent offers `loadSession`, so its chat holds the conversation so far; an agent with only `session/resume` replays nothing, and its chat starts at the resume.

The history list adds each Codex home's `thread/list` (sorted by update time, at most 50 per home), read through a one-shot app-server and kept 60 s per home. Each home due a read gets an equal share of what is left of an 8 s budget; a home that does not answer adds no rows and is asked again after 10 s. A thread without an absolute folder is left out. Its title is the thread's name, else its preview, cut to 80 characters. A viewer's `history-list` while its last is not answered is dropped.

### Queries

| `op` | `args` | `data` |
|---|---|---|
| `commands` | none | `{items}`, each `{name, description, argument_hint}`: the live session's slash commands, from Claude's answer to `initialize` and its `commands_changed` messages |
| `files` | `q`, a search string of at most 200 characters | The matching files of the git repository, at most 50 |
| `changes` | none | The working tree's changes |
| `diff` | `path`, a file | One file's diff |

`cwd` must resolve to a folder inside the configured roots. Each op runs on its own thread with its own timeout (5 s for `commands` and `files`, 10 s for `changes` and `diff`); an answer is capped at 900 KiB. The panel waits 12 s for an answer, and 10 s for a history list.

### Uploads

`upload-begin` names the file and its exact size (at most 10 MiB; a session's folder holds at most 100 MiB). The panel sends chunks of at most 384 KiB of raw bytes, in order, and `upload-end` carries the `ack` that the final `ack` frame answers, with the absolute `path` where the file landed. Files land only under the agent's attachments folder for that session, in a folder with mode 0700 and files with mode 0600, opened without following links, with a random prefix on the name. An open transfer that stalls for 60 seconds is dropped, and stored files are deleted after 7 days.

Claude Code is granted that folder with `--settings`, not `--add-dir`; see [Claude Code facts](claude-code.md#extra-folders).

### Browsers

Browsers do not speak this protocol. A browser opens `/ws/session/<id>` on the panel, behind Cloudflare Access, and its first frame is `{"t": "streams", "chat": bool}`, nothing more. Then it sends:

| `t` | Fields | Does |
|---|---|---|
| `prompt` | `text`, `ack` | Sends a prompt |
| `decide` | `request_id`, `decision` or `answers`, `ack` | Answers a request, with what core's answer route returned |
| `interrupt` | `ack` | Interrupts the turn |
| `mode` | `mode`, `ack` | Changes the permission mode, one of Tether's six names |
| `model` | `model`, optional `effort`, `ack` | Changes the model, a catalog `value`, and with `effort` the model's effort |
| `chat-resume` | `since` | Attaches the chat from the last `since` the browser got |
| `presence` | `active` | See below |

The relay rebuilds a `prompt`, `decide`, `interrupt`, `mode` or `model` with the session from the socket's URL and its own ack id, forwards it to the agent, and answers the browser `{"t": "ack", "ack", "ok", "reason"?, "queued"?, "steered"?, "next_turn"?}` with the browser's ack id, the agent's reason and, when the agent says so, `queued: true` (a prompt held until the running turn ends), `steered` (a boolean: true for a prompt that went into the running turn, false for one that started a turn) and `next_turn` (a boolean: a mode, model or effort change the next turn takes). A `model` frame's optional `effort` is passed on with it. Every ack of the agent reaches the tab that sent the frame, and no other. It refuses on its own, without asking the agent, a `mode` that is not one of Tether's six names and a `model` that is not a token of 1 to 64 letters, digits, `.`, `_`, `[`, `]` or `-` or whose `effort` is not 1 to 32 letters, digits, `.`, `_` or `-` (`bad_frame`), a prompt whose text is empty or not a string (`bad_request`) or too long (`too_long`), a malformed decide (`bad_decision`), and any frame for a machine whose agent is not connected or goes away before it answers (`offline`); a browser that hears no ack within 10 s takes the frame as not sent. There is no keyboard to hold: the protocol keeps prompts and answers apart. Any other frame gets `{"t": "error", "reason": "unknown_frame"}`. The relay also sends `{"t": "agent", "online": bool}` when the Mac's agent comes or goes, `{"t": "chat-reattach"}` after the agent reconnects, and `{"t": "chat-error", "reason": "bad_since"}` for a `chat-resume` it cannot use.

A browser also sends `{"t": "presence", "active": bool}` on its session socket, on any stream: on connect, when the tab is hidden or shown, when the page is left, when 2 minutes pass without `pointerdown`, a `pointermove` that moved, `keydown`, `touchstart`, `touchmove` or `wheel` (never `scroll`, which the chat's own auto-scroll fires), and every 15 seconds while active. `active` is true while the tab is visible and had input in the last 2 minutes. The panel never answers it and never forwards it to the agent. A viewer counts as watching while its last frame said `active` less than 40 s ago. Each second the panel compares the set of watched session ids with the one it last reported, and puts the whole set to core's `PUT /api/presence` `{"session_ids": [...]}` when it changed, and every 15 s while it is not empty. After a failed report the next one waits 15 s, unless the set lost a session core may still hold: that one is tried again after 3 s. When the panel stops, it puts the empty set once, best effort.

The bot reaches the same frames through the panel's internal listener: `POST /internal/sessions/<id>/prompt` with `{text}`, `/decide` with `{request_id, decision | answers}` and `/interrupt` with no body, each with the telegram token. The answer is 200 `{"sent": true}`, 409 `{"reason": "stale" | "busy"}` (`busy` also when Claude has not answered `initialize` yet), 400 `{"reason": "bad_decision" | "too_long" | "bad_frame" | "model_command"}` when the agent did not take the frame (the Mac is up, and sending it again fails again), 503 `offline` (the agent is not connected or does not answer, and any other refusal of the agent), 404 `not_platform` (an external session, an unknown one, or one the agent does not run), 502 `core_unreachable` when the session lookup fails, and 400 `bad_request` for a body it does not take. A request body is read up to 1 MiB: a larger `Content-Length`, or a stream that passes the limit, is refused as `bad_request` before the body is parsed. The bot shows a 400 with the agent's reason as "did not accept that" (a prompt's `model_command` as its own line) and never sends it again by itself; a prompt's `stale` reads as not sent because Claude stopped, not as a closed request.

A browser opens the machine shell on `/ws/shell/<machine_id>`, behind Cloudflare Access and with the panel's Origin. With no agent connected, the panel accepts the socket, sends `closed {offline}` and closes it without asking core. Otherwise it asks core's `POST /api/machines/<id>/shell` with its own viewer id, `uuid4().hex`, which the browser never sees; a refusal closes the socket with 1008, and a core that does not answer with 1011. Then the frames are:

| Direction | `t` | Fields |
|---|---|---|
| browser to panel | `open` | `cols`, `rows`; the first frame, within 5 s, and nothing else |
| browser to panel | `in` | `data` |
| browser to panel | `resize` | `cols`, `rows` |
| browser to panel | `close` | none; kills the shell now, and the panel closes the socket with 1000 and sends no `closed` |
| panel to browser | `opened` | none |
| panel to browser | `out` | `b64` |
| panel to browser | `closed` | `reason`: the agent's reasons, plus `offline` (no agent, or it went away), `timeout` (no `shell-opened` in 10 s) and `bad_frame` |
| panel to browser | `error` | `reason`: `too_long` or `bad_frame`, for an `in` or `resize` it dropped |

The panel rebuilds every frame as the agent's `shell-open`, `shell-in`, `shell-resize` or `shell-close` under its viewer id, and passes the agent's `shell-opened`, `shell-out` and `shell-closed` on only when they come from that machine's live socket and name its current viewer; a reason the agent sends outside its list reads `failed`. A first frame that is not exactly `open` with two dimensions gets `closed {bad_frame}` and a 1008 close. An `in` whose `data` is over 64 Ki characters gets `error {too_long}`, and one that is not a string, a `resize` without two integers from 1 to 1000, or any other frame gets `error {bad_frame}`; none of these reaches the agent. A new open takes the shell over: the old tab gets `closed {taken}`. Every other `closed` ends the socket with 1000. A socket that ends without `close` sends `shell-close {linger: true}`, and so does an `opened` or `out` the tab does not take within 5 s; `close` sends `linger: false`.

## Liveness files

The agent touches an `agent.alive` file only while every long-lived loop (claim, heartbeat, panes, forwarder, external tracker) has made progress within its own bound, which is 90 s for claim, heartbeat and forwarder and 30 s for panes and external. A hung loop stops the file, and the watchdog restarts the agent when the file is older than 300 s, or when the process is gone for 60 s. The watchdog restarts at most 3 times an hour; a crash-loop fuse stops the job after repeated crashes and leaves it for a person to clear (`tether ctl start`). The file locations are in [configuration](configuration.md).

## The Mac app contract

The Mac app never reads the agent's code. It runs `tether ... --json` and reads two state files the agent writes, and it decodes only what [`mac/Contract/`](../../mac/Contract) shows.

| Source | Fixture |
|---|---|
| `tether status --json` | `wm-status-v1.json` (and `wm-status-noplist-v1.json`, `wm-status-unknown-v1.json` for the cases where the watchdog's plist is gone or launchd did not answer) |
| the agent's status file | `status-v1.json`; `handoffs` lists the handoff records as `[{session_id, at}]`, by session id |
| the watchdog's status file | `watchdog-v1.json` |
| `tether doctor --json` | `wm-doctor-v1.json` |
| `tether ctl ... --json` | `wm-ctl-v1.json` |
| `tether config get --json`, `config set --json` | `wm-config-v1.json`, `wm-config-set-v1.json` (`wm-config-set-codex-homes-v1.json` for the `codex_homes` key) |
| `tether tools --json`, `tools latest --json` | `wm-tools-v1.json`, `wm-tools-latest-v1.json` |
| `tether tools run --json` | `wm-tools-run-v1.jsonl` |
| `tether tools prepare cswap --json` | `wm-tools-prepare-v1.json` |
| `tether pair --json` | `wm-pair-v1.json` |
| `tether join --json` | `wm-join-v1.jsonl`, `wm-join-denied-v1.jsonl` |
| `tether accounts switch --json` | `wm-accounts-switch-v1.json` |
| `tether machine rename --json` | `wm-machine-rename-v1.json` |
| any failure | `wm-failure-v1.json`, and `wm-errors-v1.json` for the table of codes and texts |
| the GitHub CLI's `gh release view --json` | `gh-release-view.json` (GitHub's answer, read only by the app, so it has no `"v"`) |
| an older agent | `wm-status-0.5-v1.json`, `wm-tools-0.5-v1.json` |

### Rules

- Every document is `{"v": 1, ...}`. The app checks `"v"` before anything else: a document with a higher `"v"` may have any shape, and the app shows that it is newer instead of decoding it. Keys are `snake_case`; times are UTC ISO 8601 with seconds and `Z`.
- A change that only adds keys keeps `"v"`. A change that removes or retypes a key raises it.
- A command the app needs only on newer agents is listed in `tether status --json` under `commands`. The app offers the feature only when its entry is there. The list is `ADDED_COMMANDS` in [`agent/wm_agent/cli.py`](../../agent/wm_agent/cli.py), and an entry is added only once the command works.
- The two `*-0.5-v1.json` fixtures are an older agent's answers, kept byte for byte so the app keeps reading that agent. A test pins their hashes.
- Fixtures hold neutral values only: no real host, name, address or token.
- A `tether tools --json` row carries `group` (`agent`, `accounts`, `system` or `helper`); the app sections the Tools list by it, so an agent it does not know yet still lands in Agents. `wm-tools-0.5-v1.json` has no `group`.

### Two suites, one directory

The same files are read by both test suites, so neither side can drift alone:

- **The agent** ([`agent/tests/test_contract.py`](../../agent/tests/test_contract.py) and the tests of each command) compares the real answer of each command with its fixture. The rule, in [`agent/tests/contract.py`](../../agent/tests/contract.py): at every object level the key sets are equal, list elements match the fixture's first element, two non-null scalars have the same JSON type, and `null` on either side passes. A test also fails when `mac/Contract/` holds a file that is not listed.
- **The app** (`mac/WMKit/Tests/WMKitTests`) decodes every fixture with the same decoder the app uses and checks what the app shows for it.

To change an answer: change the command, change its fixture in the same commit, and run both suites (`uv run --with pytest pytest agent/tests/test_contract.py`, and `swift test` in `mac/WMKit`). A fixture that is only edited, without the command changing, is a lie about the agent; a command that changes without its fixture fails the agent's test.
