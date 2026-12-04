# Protocol

Three interfaces carry data between Tether's parts. This page is their reference.

| Interface | Between | Carried by |
|---|---|---|
| [Machine API](#machine-api) | the agent and core | HTTPS requests with a bearer token |
| [Agent socket](#agent-socket) | the agent and the panel | one websocket per Mac, opened by the agent |
| [Mac app contract](#the-mac-app-contract) | the `tether` CLI and the Mac app | JSON on stdout and two state files |

Inside a Mac, hooks and `tether ask`, `report` and `meta` reach the agent through [the spool](#the-spool), a folder of files.

The agent is the only part that talks to Claude Code and tmux. Everything it sends is built from an allowlist of fields: prompt text, tool output, file contents and tokens are never logged.

## Machine API

Every request carries `Authorization: Bearer <machine token>` and a JSON body, and uses the server saved by `tether pair` or `tether join`. Core answers JSON.

`CoreClient` (`agent/wm_agent/http.py`) retries transport errors and 5xx answers on a ladder of six attempts when a caller asks for it, and returns a 4xx at once. A request that went out whole and got no answer (a read timeout, a dropped connection) is marked as possibly sent, and `tether run` then refuses to start a second `claude`.

| Request | Used by | Purpose |
|---|---|---|
| `POST /api/machines/pair` | `tether pair` | Trade a pairing code for `machine_id` and a token (no token yet) |
| `POST /api/machines/join`, `/join/poll`, `/join/cancel` | `tether join` | Ask to connect without a code, poll for approval, withdraw the request |
| `GET /api/machine/whoami` | the agent | The machine's name, and the check the panel makes for a socket |
| `POST /api/machine/heartbeat` | the agent | Liveness, tmux snapshot, accounts, recent folders |
| `POST /api/machine/commands/claim?wait=25` | the agent | Long-poll for the next command |
| `POST /api/machine/commands/<id>/result` | the agent | Answer a claimed command |
| `POST /api/machine/events` | the agent | A batch of hook events from the spool |
| `POST /api/machine/sessions` | `tether run`, the agent | Register a `local` session, or a `claude` the agent did not start (an external session) |
| `GET /api/machine/external-sessions` | the agent | The external sessions core holds, checked again after an outage |
| `PATCH /api/machine/name` | `tether machine rename` | Rename this Mac |
| `POST /api/machine/watchdog-installed` | `tether install --watchdog` | Record that the watchdog is installed |
| `POST /api/machine/watchdog`, `/watchdog/events`, `/watchdog/commands/claim`, `/watchdog/commands/<id>/result` | the watchdog | Its own heartbeat and events, and the owner's start, stop, restart and update commands |
| `GET /api/health` | `tether doctor`, the watchdog | Whether core answers |

### Heartbeat

Every 15 seconds the agent posts `{agent_version, cswap_version, pid, boot_time, roots, sessions, power}` and, when they changed or are due, `accounts` (read from `cswap list --json` every 60 seconds or after an account switch) and `recent_folders` (every 5 minutes). `sessions` is the snapshot of the tmux sessions the agent owns: for each, `session_id`, `generation`, `pane_dead`, `exit_status` and `pane_pid`.

- Before every snapshot the agent flushes the spool, so after an outage core sees the agent's own end events before a snapshot that omits the session.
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

A fork's `start` carries `fork_from`, the source's Claude session id, and a fork from a chosen message also `fork_at`, the `uuid` of that prompt's transcript line: identifiers, never the text. `fork_at` comes only with `fork_from`. Core queues a `start` with `fork_at` only for an agent of 0.8.0 or later, and refuses the fork otherwise with "<machine> runs agent <version>; update it to 0.8.0 first", so an older agent never starts a whole copy instead.

Owner text reaches `claude` as one argv item or as typed keys, never through a shell. The agent answers with `POST .../result` and `{status, detail, data}`, where `status` is `done` or `failed`. A result that core refuses with a 5xx is retried for 120 seconds.

Core decides a command's fate from the clock:

| Situation | Outcome |
|---|---|
| Not claimed within 60 s | `expired` ("machine unreachable") |
| Claimed, no result within 90 s (`start`, `resume`, `stop`, `switch_account`), 60 s (`worktree_remove`) or 15 s (`list_dir`) | `failed` |
| A result arrives after that | Stored, and changes nothing |

There is no re-offer and no attempt count.

### Events

`tether hook <event>` writes one spool line per Claude Code event. The forwarder sends the lines in order, in batches of at most 100 events or 512 KiB, to `POST /api/machine/events` as `{"events": [...]}`. Core deduplicates by `event_id`. A batch that core refuses with 400, 404, 409, 413 or 422 is retried one event at a time, and only an event core refuses alone is dropped. Any other failure leaves the spool untouched and is retried.

## The spool

The spool is a folder of files the hook, `tether ask`, `tether report` and `tether meta` write and the forwarder reads. Its location is in [configuration](configuration.md); `WM_SPOOL` overrides it.

- **Day files** `<UTC date>.jsonl`. Each line is one JSON record written with a single `write()` on an append-only descriptor, so lines from concurrent hooks never interleave.
- **Record** `{v: 1, event_id, at, type, claude_session_id, cwd, claude_pid, claude_pid_start, wm_session_id, session_id, generation, fields}`. `type` is a Claude Code hook event (`SessionStart`, `UserPromptSubmit`, `PermissionRequest`, `PermissionDenied`, `PostToolUse`, `PostToolUseFailure`, `Elicitation`, `ElicitationResult`, `Notification`, `Stop`, `StopFailure`, `SessionEnd`, and `PreToolUse` for `AskUserQuestion` only), `wm.ask`, `wm.report` or `wm.meta` from the session commands, or `wm.ended` and `wm.startup_timeout`, which the agent writes itself. `fields` holds only allowlisted values: for example the tool name, a hash of the call (`call_key`), the question and option labels of an `AskUserQuestion`, never the tool input or output.
- **Blobs** `<event_id>.json`: the body of a `wm.report`, referenced by name from its record and deleted once forwarded.
- **Waiting markers** `<claude_pid>.waiting.<kind>.<key>.<nonce>`, where `kind` is `permission`, `question` or `notify`. A marker exists while a dialog is open. The fast-path hook script starts no Python for a `PostToolUse` event unless its Claude Code process has a marker, and the terminal and mode frames refuse to type while one is open (`dialog_open`).
- **Offsets** `offsets.json` records, per day file, how many bytes core has accepted. It moves only after a 2xx for the events it covers and is replaced atomically, so a crash resends a batch and never loses one.
- **Pruning** Day files before yesterday (UTC) that are fully forwarded are deleted.

## Agent socket

The agent opens one websocket to the panel at `wss://<host>/ws/agent` (`ws://127.0.0.1:<port>` for a local stack), derived from the server saved by `pair`. The socket carries the terminal, the chat, read queries, the permission-mode switch and attachment uploads. It is a window onto the Mac, never a control path: the agent's loops never wait for it, and a socket that is down costs nothing but the live view.

Core is not on this path. The panel authenticates the socket with the `X-WM-Machine-Token` header by calling core's `GET /api/machine/whoami`, then routes every frame by the machine id that call returned, never by a field of the frame. A socket without a valid token is closed with code 1008. The panel calls `whoami` once more after it registers the socket, so a machine removed during the handshake has its socket closed with 1008 as well: the second call is refused (401 or 403) or names another machine. A core that does not answer that second call, or answers it with any other error, leaves the socket open.

All frames are JSON text objects with a string field `t` that names the kind. Unknown kinds and malformed frames are dropped. Frame contents are never logged.

### Connection

| Setting | Value |
|---|---|
| Open and close timeout | 10 s and 5 s |
| Reconnect | Exponential from 1 s, doubled each time to a cap of 30 s, each delay multiplied by a random 0.75 to 1.0; a connection that lasted 30 s resets the ladder |
| Largest frame the agent accepts | 1 MiB (the websocket client's default); the panel keeps its own frames well below |
| Terminal batching | Pane bytes are sent at most every 0.1 s, in frames of at most 64 KiB; a longer chunk keeps its tail and says how many bytes were elided |
| Terminal backlog | At most 512 chunks wait for a slow socket; the oldest is dropped, with a marker in the stream |
| Reliable backlog | At most 4 frames; a producer waits for room, so a transcript reader falls behind instead of losing entries |

Terminal output is lossy by design. Chat, history and query answers are lossless: they go through the reliable queue.

### Panel to agent

| `t` | Fields | Does |
|---|---|---|
| `keys` | `session`, `text`, optional `enter`, `guard`, `expect`, `ack` | Types `text` into the session's pane (and Enter when `enter` is true). `guard: "prompt"` types nothing while a dialog is open or before the session's first hook (`dialog_open`). `expect` is a label that must be on the pane's screen, or nothing is typed (`dialog_changed`). Acked when `ack` is present |
| `resize` | `session`, `cols`, `rows` | Resizes the pane's window; each dimension is an integer from 1 to 1000 |
| `attach` | `session`, `viewer` | A browser opened the terminal: replay the session's recent output to that viewer |
| `chat-attach` | `session`, `viewer`, `since`, `cwd`, `claude_session_id` | Start streaming the conversation's transcript to `viewer`, from the byte offsets in `since` (an object per file, or null) |
| `chat-detach` | `session`, `viewer` | Stop |
| `history-list` | `viewer` | List this Mac's past conversations |
| `query` | `id`, `op`, `session`, `cwd`, `args` | A read-only question about a session's folder. `op` is `commands`, `files`, `changes` or `diff` |
| `mode` | `session`, `target`, `ack` | Switch the permission mode of a live session; refused while a dialog is open or before the session's first hook (`dialog_open`) |
| `upload-begin` | `id`, `session`, `name`, `size` | Start an attachment upload |
| `upload-chunk` | `id`, `seq`, `b64` | The next chunk, base64, in sequence from 0 |
| `upload-end` | `id`, `ack` | Finish; the file is renamed into place |

`session` is the decimal core session id as a string. A session the agent does not know, or one that is not a `platform`, `local` or `unknown` origin (an external session has no tmux pane of its own), gets no keys: a `keys` frame is acked `not_mapped`, and other frames are dropped. `viewer` is an opaque string of at most 128 characters that names one browser tab; replies carry it back so the panel can address one tab.

### Agent to panel

| `t` | Fields | Meaning |
|---|---|---|
| `out` | `session`, `b64`, optional `viewer` | Pane bytes, base64. With `viewer` it is a replay for one tab; without, it goes to every viewer |
| `ack` | `ack`, `ok`, optional `reason`, `mode`, `path` | The answer to a `keys`, `mode` or upload frame that carried an `ack` |
| `chat` | `session`, `viewer`, `file`, `entries` | Transcript lines. `file` is `{main: <id>}` or `{subagent, tool_use_id, agent_type}`, where `tool_use_id` is the id of the `Task` or `Agent` call that started the subagent, or null while none is known; each entry is `{start, end, line}`, the byte range and the raw JSON line. A frame holds at most 256 KiB of lines. A frame for `{main: <id>}` with an empty `entries` list ends the replay of a `chat-attach` |
| `history` | `viewer`, `items` | At most 50 conversations, each `{claude_session_id, cwd, title, last_at}` |
| `answer` | `id`, `ok`, `data` or `reason` | The answer to a `query` |

### Refusal reasons

An `ack` or `answer` with `ok: false` carries a short `reason` code.

| Frame | Reasons |
|---|---|
| `keys` | `not_mapped`, `dialog_open`, `dialog_changed`, `tmux_refused` |
| `mode` | `not_mapped`, `dialog_open`, `forbidden` (the mode is in `forbidden_modes`), `bad_target`, `busy` (a switch of this session still runs), `mode_unknown`, `mode_unreachable`, `tmux_refused` |
| `query` | `unknown_op`, `bad_request`, `busy` (8 queries in flight), `outside_roots`, `no_folder`, `timeout` |
| upload | `not_mapped`, `bad_name`, `bad_sequence`, `too_large`, `quota`, `io` |

The `mode` ack also carries the `mode` the screen shows at the end. The agent switches mode by pressing Shift+Tab and reading the footer of the pane (see [Claude Code facts](claude-code.md#permission-modes)); it gives up after a bounded number of presses. One switch per session runs at a time; a `mode` frame for a session whose switch still runs is refused `busy`, not queued.

### Chat

A viewer attaches with `chat-attach`. The agent finds the conversation's transcript, which must lie under Claude Code's `projects` folder after resolving links and be a regular file, and replays its lines as `chat` frames: from the offsets in `since` for each file `since` names, otherwise the file's last 200 lines. One replay reads at most 1 MiB of each file and 4 MiB across all files; what it did not reach follows as ordinary frames, after the end of the replay. The agent sends a replay at up to 1 MiB of frames per 0.25 s pass, so one large replay does not hold the other viewers' frames.

A subagent's call is the `toolUseId` of its meta file. A teammate's meta file has no `toolUseId`, only the `name` its `Agent` call gave it in `input.name`, so its call is the `Agent` call with that name. Teammates are paired with the calls of their name by time: each teammate, earliest first, takes the latest call of that name not yet taken that started at or before its file's first line. A teammate is never paired with a call made after its first line, also when its name has one call. Only one call and one teammate of a name, with either time missing, pair without a time. A teammate left without a call that way (no such call, a start time it shares with another, a nearest call tied with another, or no time) is sent with a null `tool_use_id`.

The replay sends a subagent file that `since` does not name only when it belongs to the lines replayed: its call is a `Task` or `Agent` call among the replayed main lines or among the lines of a subagent file the replay sends, or, when no call is known for it, the file was modified at or after the first replayed main line with a `timestamp`. On a resume (`since` names the main file), a tool result among the replayed lines also counts for its call. Any other subagent file is not read. It is sent, from its last 200 lines, once it changes after the attach (checked about once a second) or once a later line, of the main file or of a subagent file, holds its call.

The replay ends with one `chat` frame for the main file, `{main: <id>}`, with `entries: []`. It is sent after every attach the agent accepts, also when the transcript is missing, empty or not a regular file, so an empty `entries` list for `main` after an attach means the replay is done: a viewer that has no lines by then has an empty conversation. An attach the agent refuses (a session id that is not a UUID, or a transcript outside the `projects` folder) or whose replay fails sends no frames at all.

Then the agent tails the main file and the subagent files it follows, sending new lines every 0.25 seconds, and follows a subagent file that appears after the attach from its first line. A reconnect clears every attachment: the panel asks each chat viewer to attach again, with the `since` it holds. A chat frame the panel cannot send closes that viewer with code 1013, and the browser resumes from its own offsets.

### Queries

| `op` | `args` | `data` |
|---|---|---|
| `commands` | none | `{items}`: the slash commands, skills and agents visible from the folder |
| `files` | `q`, a search string of at most 200 characters | The matching files of the git repository, at most 50 |
| `changes` | none | The working tree's changes |
| `diff` | `path`, a file | One file's diff |

`cwd` must resolve to a folder inside the configured roots. Each op runs on its own thread with its own timeout (5 s for `commands` and `files`, 10 s for `changes` and `diff`); an answer is capped at 900 KiB. The panel waits 12 s for an answer, and 10 s for a history list.

### Uploads

`upload-begin` names the file and its exact size (at most 10 MiB; a session's folder holds at most 100 MiB). The panel sends chunks of at most 384 KiB of raw bytes, in order, and `upload-end` carries the `ack` that the final `ack` frame answers, with the absolute `path` where the file landed. Files land only under the agent's attachments folder for that session, in a folder with mode 0700 and files with mode 0600, opened without following links, with a random prefix on the name. An open transfer that stalls for 60 seconds is dropped, and stored files are deleted after 7 days.

Claude Code is granted that folder with `--settings`, not `--add-dir`; see [Claude Code facts](claude-code.md#extra-folders).

### Browsers

Browsers do not speak this protocol. A browser opens `/ws/session/<id>` on the panel, behind Cloudflare Access, and its first frame `{"t": "streams", "terminal": bool, "chat": bool}` names what it wants. The panel keeps one keyboard per session (a writer claim that expires after 60 seconds without typing) and translates between the browser's frames and the ones above.

A browser also sends `{"t": "presence", "active": bool}` on its session socket, on any stream: on connect, when the tab is hidden or shown, when the page is left, when 2 minutes pass without `pointerdown`, a `pointermove` that moved, `keydown`, `touchstart`, `touchmove` or `wheel` (never `scroll`, which the chat's own auto-scroll fires), and every 15 seconds while active. `active` is true while the tab is visible and had input in the last 2 minutes. The panel never answers it and never forwards it to the agent. A viewer counts as watching while its last frame said `active` less than 40 s ago. Each second the panel compares the set of watched session ids with the one it last reported, and puts the whole set to core's `PUT /api/presence` `{"session_ids": [...]}` when it changed, and every 15 s while it is not empty. After a failed report the next one waits 15 s, unless the set lost a session core may still hold: that one is tried again after 3 s. When the panel stops, it puts the empty set once, best effort.

Keys from a browser that reach the agent are also reported to core's `POST /api/sessions/<id>/typed`, at most once a minute per session and in the background, so a core that is slow or down never holds them. The bot reports every send it makes, best effort, ignoring a core that is down or refuses. Core uses the reports only for the [remote action notice](../security.md#actions-from-the-panel-or-telegram).

## Liveness files

The agent touches an `agent.alive` file only while every long-lived loop (claim, heartbeat, panes, forwarder, external tracker) has made progress within its own bound, which is 90 s for claim, heartbeat and forwarder and 30 s for panes and external. A hung loop stops the file, and the watchdog restarts the agent when the file is older than 300 s, or when the process is gone for 60 s. The watchdog restarts at most 3 times an hour; a crash-loop fuse stops the job after repeated crashes and leaves it for a person to clear (`tether ctl start`). The file locations are in [configuration](configuration.md).

## The Mac app contract

The Mac app never reads the agent's code. It runs `tether ... --json` and reads two state files the agent writes, and it decodes only what [`mac/Contract/`](../../mac/Contract) shows.

| Source | Fixture |
|---|---|
| `tether status --json` | `wm-status-v1.json` (and `wm-status-noplist-v1.json`, `wm-status-unknown-v1.json` for the cases where the watchdog's plist is gone or launchd did not answer) |
| the agent's status file | `status-v1.json` |
| the watchdog's status file | `watchdog-v1.json` |
| `tether doctor --json` | `wm-doctor-v1.json` |
| `tether ctl ... --json` | `wm-ctl-v1.json` |
| `tether config get --json`, `config set --json` | `wm-config-v1.json`, `wm-config-set-v1.json` |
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

### Two suites, one directory

The same files are read by both test suites, so neither side can drift alone:

- **The agent** ([`agent/tests/test_contract.py`](../../agent/tests/test_contract.py) and the tests of each command) compares the real answer of each command with its fixture. The rule, in [`agent/tests/contract.py`](../../agent/tests/contract.py): at every object level the key sets are equal, list elements match the fixture's first element, two non-null scalars have the same JSON type, and `null` on either side passes. A test also fails when `mac/Contract/` holds a file that is not listed.
- **The app** (`mac/WMKit/Tests/WMKitTests`) decodes every fixture with the same decoder the app uses and checks what the app shows for it.

To change an answer: change the command, change its fixture in the same commit, and run both suites (`uv run --with pytest pytest agent/tests/test_contract.py`, and `swift test` in `mac/WMKit`). A fixture that is only edited, without the command changing, is a lie about the agent; a command that changes without its fixture fails the agent's test.
