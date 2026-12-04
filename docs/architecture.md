# Architecture

Tether runs and watches Claude Code sessions on the owner's Macs from a web panel and a Telegram bot. This page shows the parts, how one session's data moves between them, and the rules the code keeps. How a session lives is in [sessions.md](sessions.md); tokens, Access and what is never stored are in [security.md](security.md); the wire formats are in [reference/protocol.md](reference/protocol.md).

## System context

```mermaid
flowchart LR
  owner(["Owner<br/>browser, phone, Mac"])
  subgraph tether ["Tether"]
    server["Server apps<br/>core, panel, telegram"]
    macs["Each paired Mac<br/>agent, watchdog, Tether.app"]
  end
  access["Cloudflare Access"]
  tgapi["Telegram Bot API"]
  pushsvc["Browser push services"]
  claude["Claude Code<br/>on each Mac"]
  cswap["cswap<br/>Claude accounts"]
  github["GitHub<br/>releases"]

  owner -- "panel, signed in" --> access --> server
  owner -- "chats with the bot" --> tgapi
  server -- "long poll, send, edit" --> tgapi
  server -- "Web Push" --> pushsvc --> owner
  macs -- "HTTPS and one websocket,<br/>machine token" --> server
  macs -- "tmux, hooks, transcripts" --> claude
  macs -- "list, switch" --> cswap
  owner -- "menu bar app" --> macs
  macs -- "agent install, app update" --> github
```

- **One owner.** Every linked Telegram chat and every signed-in browser has the owner's full control. There are no other users and no roles.
- **Account and project agnostic.** Tether drives whatever `claude` and cswap accounts a Mac has, in any folder. It calls cswap and never reimplements it.
- **The Macs dial out.** No Mac accepts a connection. Each agent reaches the server over HTTPS and holds one outbound websocket.

## Containers

```mermaid
flowchart TB
  subgraph browser ["Browser or installed web app"]
    spa["Tether Panel SPA<br/>React, panel/web"]
  end
  subgraph edge ["Cloudflare and Traefik"]
    acc["Access<br/>browser paths only"]
  end
  subgraph host ["Coolify host, Docker network"]
    panel["panel<br/>FastAPI shim and relay<br/>:8080 public, :8001 internal"]
    core["core<br/>stdlib HTTP API and scheduler<br/>:8000, the only Postgres client"]
    pg[("Postgres")]
    tg["telegram<br/>stdlib bot, outbox delivery"]
  end
  subgraph mac ["A paired Mac"]
    app["Tether.app<br/>menu bar controller"]
    launcher["agent-launcher<br/>inside Tether.app"]
    agent["tether agent<br/>daemon"]
    wd["tether watchdog"]
    tmux["tmux -L wm<br/>cs-ID panes running claude"]
    hook["tether hook<br/>spool files"]
  end

  spa -- "/_api/*, /ws/session/:id" --> acc --> panel
  panel -- "panel token" --> core
  tg -- "telegram token" --> core
  tg -- "typing: /internal/*" --> panel
  core --> pg
  agent -- "/api/machine/*, machine token" --> core
  wd -- "/api/machine/watchdog/*" --> core
  agent -- "/ws/agent, machine token" --> panel
  agent --> tmux
  tmux -- "claude fires hooks" --> hook
  hook -- "spool lines" --> agent
  app -- "runs tether --json,<br/>reads status files" --> agent
  launcher -. "launchd starts" .-> agent
  launcher -. "launchd starts" .-> wd
```

| Container | Runs as | Talks to | Holds |
|---|---|---|---|
| core | Python stdlib `ThreadingHTTPServer` plus a scheduler thread, `psycopg` and `cryptography` | Postgres | Every durable fact: machines, sessions, events, commands, the notification outbox, schedules, the Telegram bot and chats |
| Postgres | Postgres 17 | core only | The schema in [db/schema.sql](../db/schema.sql) |
| panel | FastAPI and uvicorn | core (HTTP), each agent (websocket in), browsers, push services | Nothing durable: socket registrations and the writer claim live in memory |
| telegram | Python stdlib only, three threads | core, the panel's internal listener, Telegram | Nothing durable; it follows core's bot config |
| agent | `tether agent`, a LaunchAgent in the owner's GUI session | core, the panel, tmux, cswap, git | The spool, offsets, pane captures, attachments and status files under the agent's state folder |
| watchdog | `tether watchdog`, a second LaunchAgent | core, launchctl | `watchdog.json` and its own markers |
| Tether.app | SwiftUI menu bar app | the `tether` CLI and two status files, never the server | Its own preferences, and on Apple silicon the built-in agent in `Contents/Resources/agent` |

The server apps, their ports and domains are set up as in [deploy.md](deploy.md). Every environment variable is in [reference/configuration.md](reference/configuration.md).

## Routing

- **One host.** The panel owns the host root. Core's route is the `/api` path prefix with "keep paths as-is", so `/api/health` reaches core as `/api/health`, and the longer `/api` rule outranks the panel's root route.
- **Two kinds of caller.** Browser paths (`/_api/*`, `/ws/session/*`, `/sw.js`, the SPA routes) sit behind Cloudflare Access. Machine paths (`/api/*` and `/ws/agent`) bypass Access and authenticate with bearer tokens. A browser path never moves under `/api/*`.
- **The panel's internal listener** (port 8001) is in no domain. telegram reaches it only as `http://wm-panel:8001` on the Docker network. Network aliases are `wm-core` and `wm-panel`.

## Codemap

Names, not links: search for them. Each component's README has its run and test commands.

### core (`core/wm_core`)

- `main` validates the environment, applies `db/schema.sql` with a boot retry, then starts the HTTP server and the scheduler thread.
- `http` is the router and the server: one `dispatch`, a body cap, route scopes. `auth` turns an `Authorization` header into a principal with scopes.
- `machines` handles pairing, machine tokens, heartbeats and renames. `joins` handles connect requests without a code.
- `commands` is the machine command queue: insert, the long-poll claim, results, expiry.
- `sessions` holds the session rows and routes, the one guarded `end_session`, and the reconcile against heartbeat snapshots.
- `events` ingests spooled hook events. `states` is the pure state machine: one event in, one effect out. `answers` handles answer buttons, whole answers to a question dialog and dialog replies. `dialog_keys` maps an answer to the keys a dialog needs.
- `notify` builds every message's words and dedupe key. `outbox` and `deliveries` lease them to Telegram (per chat) and to web push. `tgsettings` holds quiet hours and the level per kind. `presence` holds the sessions the owner is watching in the panel, in memory, which make their own notices silent.
- `schedules` and `recurrence` hold scheduled starts. `scheduler` runs the 15-second tick.
- `watchdog` holds the watchdog's commands, events and heartbeat.
- `telegram_bot` and `telegram_chats` hold the owner's bot and the linked chats. `secrets` is the only module that encrypts or decrypts.
- `telegram_topics` holds each session's Telegram topic per chat and answers the topic routes.
- `prs` stores each session's pull request from the heartbeat, derives its status and writes the `pr` notice on a change.
- `push` stores push subscriptions. `health` serves `/api/health`.

### panel (`panel/wm_panel`, `panel/web`)

- `main` serves the built SPA from `web/dist` on an enumerated route list, plus `/sw.js`, the manifest and `/healthz`.
- `access` verifies the Cloudflare Access assertion and the Origin on every browser request and socket.
- `shim` and `telegram_shim` are the browser API under `/_api`: one core call per route, with named body fields only. `upstream` is the single door to core.
- `ws` authenticates both socket routes. `relay` connects agents to browsers: terminal and chat frames, the writer claim, queries, history and uploads. `presence` reports to core the sessions a browser is actively watching.
- `internal` is the listener for telegram's typing and History reads. `push` and `webpush` are the Web Push sender (RFC 8291 payloads, RFC 8292 VAPID).
- `panel/web/src`: `routes` (Sessions, Session, New session, Machines, Schedules, Settings, Health), `components`, `chat` (transcript parsing and rendering), `api` (one module per core area) and `lib`. `lib/sessionOptions.ts` is the one list of models, efforts and permission modes. Design rules live in [panel/web/DESIGN.md](../panel/web/DESIGN.md).

### telegram (`telegram/wm_telegram`)

- `main` starts three workers: the poll loop (`bot`), the delivery loop (`delivery`) and the config loop (`holder`), and touches its alive file while all three turn.
- `bot` and `nav` hold the screen-based UI: a button edits the screen it is on, a command sends a fresh screen. `nav` encodes every `callback_data`.
- Screens: `home`, `sessions_view`, `machines_view`, `schedules_view`, `settings_view`, `history`, `newsession`, `lists`, `ui`.
- `rich` builds the rich form of a screen (rich HTML for `sendRichMessage`) beside its plain text; the session and machine cards and lists have one. `ui` sends and edits a screen rich, keeps the kind of the message it edits, and sends the plain text when Telegram refuses; a 404 to `sendRichMessage` turns rich off for that bot. Notices stay plain.
- `replies`, `prompts`, `answer_buttons` and `actions` turn the owner's replies and presses into answers and typing. `panel_input` calls the panel's internal route. `link` handles chat linking.
- `core` is the client for core. `tgapi` is the client for Telegram, with one pacer per bot that every call goes through (see Notifications).
- `topics` makes a session's topic, binds it in core and makes it again when the owner deleted it. The delivery loop also sweeps, when idle, the topics of archived sessions: it deletes each and acks to core. A 429 on that cleanup holds the bot like any other call. This is no new worker, so the service still runs three threads.

### agent (`agent/wm_agent`)

- `cli` is the `tether` entry point (also installed as `wm`). It imports a subcommand's module only when that subcommand runs. Subcommands: [reference/cli.md](reference/cli.md).
- `assemble` wires the daemon. `daemon` runs the claim loop, the heartbeat, the pane monitor and the alive rule. `channel` is the one websocket to the panel.
- `commands` runs machine commands. `argv` builds the `claude` command line. `tmux` is the only tmux surface. `launch` is the first process in a pane and execs `claude`.
- `hook` is the global Claude Code hook. `spool` and `forwarder` carry its records to core. `attribution` decides which session a record belongs to. `external` tracks sessions started outside Tether.
- `pane` and `terminal` capture and stream pane bytes. `chat`, `transcript` and `history` read Claude Code's transcripts.
- `queries`, `gitinfo`, `folders` and `commandscan` answer the panel's read-only questions (Changes, files, folders, commands). `attachments` receives uploads. `worktrees` and `git` handle session worktrees. `modeswitch` switches the permission mode live.
- `watchdog`, `fuse`, `ctl`, `control_lock` and `launcher` keep the daemon alive and controllable. `install` writes the hooks and the LaunchAgents from `templates/`.
- `status_cli`, `localstatus`, `statefile`, `doctor`, `tools`, `config_cli`, `accounts_cli`, `machine_cli`, `pairing` and `join` are the local contract the Mac app uses.
- `prs` reads each live session's pull request with `gh` for the heartbeat.
- `keepawake` and `power` hold the Mac awake while sessions run; `lidguard` holds `SleepDisabled` for remote access; `power.sleep_state` reads the heartbeat's `power`; `bundle` links `tether` and `wm` to the built-in agent.

### Mac app (`mac/`)

- `Tether/` is the app target: scenes and views only.
- `WMKit/Sources/WMKit` is a Swift package with the contract models (`Contract`), the `tether` client (`Client`), the logic (`Logic`), self-update (`Update`), signature checks (`Signing`), the remote access permission (`Lid`) and the Login Items status (`Launcher`).
- `WMKit/Sources/AgentLauncher` is the signed `agent-launcher` that launchd starts.
- `Contract/` holds JSON samples of the CLI's answers, the two status files and `gh release view`. The agent's tests and the Swift tests both read them, so the two sides cannot drift.

### Shared

- `db/schema.sql` is the whole schema. Core applies it on every start.
- `tests/` holds repo-wide guards: the name boundary, the old-name allowlist and the version lockstep.
- `scripts/test_db.sh` starts a throwaway Postgres for tests. `scripts/build_mac_app.sh` builds the signed and notarized app; `scripts/build_agent_bundle.sh` and `embed_agent_bundle.sh` build and embed the agent it carries.

## How a session's data flows

A session started from the panel, from the click to the first notice:

```mermaid
sequenceDiagram
  autonumber
  participant B as Browser
  participant P as panel
  participant C as core
  participant A as agent
  participant T as tmux and claude
  participant G as telegram

  B->>P: POST /_api/sessions
  P->>C: POST /api/sessions (panel token)
  C->>C: session row "starting", start command "pending"
  A->>C: POST /api/machine/commands/claim?wait=25
  C-->>A: the start command
  A->>T: launch spec, then tmux new-session cs-ID
  A->>C: command result (pane pid)
  T->>A: hook records in the spool
  A->>C: POST /api/machine/events (batch)
  C->>C: states.apply_event, notices in the same transaction
  A->>C: heartbeat every 15 s with the tmux snapshot
  B->>P: open /ws/session/ID
  A->>P: terminal and chat frames on /ws/agent
  P-->>B: frames for that session
  G->>C: POST /api/outbox/claim
  C-->>G: one delivery
  G->>C: delivered, with the Telegram message id
```

1. **Start.** The panel's shim forwards the request with the panel token. Core writes the session row and a `start` row in `machine_commands` in one transaction.
2. **Claim.** The agent's claim loop long-polls core (`wait` up to 25 s). It claims the oldest pending command that is still inside its 60-second TTL.
3. **Launch.** The agent builds the `claude` argv from a template, writes it with the folder and environment into a 0600 launch spec, and opens `cs-<id>` on its private tmux socket in one tmux call. The pane runs `python -I -m wm_agent.launch <spec>`, which reads and deletes the spec and then execs `claude`, so the pane pid is the `claude` pid. tmux never sees owner text.
4. **Events.** Every `claude` on the Mac runs the global hook. It writes one allowlisted line per event to the spool. The forwarder posts batches to core, and core deduplicates them by `event_id`. Core applies each event to the session's state and writes any notice in the same transaction.
5. **Heartbeat.** Every 15 s the agent sends its tmux snapshot, boot time and `power` state. Core reconciles: it promotes a listed pane, ends a dead one, and ends a session missing from two snapshots in a row.
6. **Watching.** The browser opens one socket per session. The agent streams pane bytes and transcript entries up its websocket. The panel forwards them by the machine id that socket proved.
7. **Typing.** A browser that holds the writer claim sends keys. The panel rebuilds them as one frame to the agent, the agent types them with `send-keys`, and the agent acks.
8. **Notices.** The telegram service leases one delivery at a time, sends it and reports the message id back. A report whose quote was cut comes with its full summary, which the bot sends after it as a file. The panel's push sender leases the same notice on its own lane and pushes it to every subscribed device.
9. **End.** A dead pane in a snapshot, or the agent's own `wm.ended` event, ends the session once, through `end_session`.

The details of each step are in [sessions.md](sessions.md).

## Invariants

These rules are easy to break and hard to see in any one file.

**Data**

- Only core talks to Postgres. telegram, the panel and the agent reach it over HTTP, so every state change has one writer.
- The schema is additive and idempotent. Core applies `db/schema.sql` on every start, against production data. A new column is an `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` at the end of the file, and a deployed `CREATE` body is never edited.
- `session_events` and `watchdog_events` are append-only.
- Silence moves nothing. Offline and asleep are computed at read time from `last_seen_at` and the last `power`, and never stored. A null snapshot (tmux could not be listed) moves no row.

**Commands and typing**

- Machine commands are argv templates on the agent. Owner text is one argv item or typed keys. It never reaches a shell, and it never becomes a tmux argument.
- A prompt that starts with `-` or names a `claude` subcommand is refused. `--` would protect a leading dash but not a subcommand name.
- A command is claimed once and answered once; it is never offered again and has no attempts. A command left pending for 60 s is `expired`. A claimed command with no result in time is `failed`: 90 s for `start`, `resume`, `stop` and `switch_account`, 60 s for `worktree_remove`, 15 s for `list_dir`. A late result is stored in `late_result` and changes nothing.
- A resume keeps the conversation id: `claude [message] --resume <id>`. A fork makes a copy: `claude [prompt] --resume <source> --fork-session --session-id <new>`. A fork from a chosen message resumes a copy the agent cut from the source's transcript: `claude [prompt] --resume <new>`. A fork may run while its source runs.
- A model or effort change is a confirmed restart: stop, wait for the end, then resume with the new value. Neither front types `/model` or `/effort`, with or without words after them, and core refuses a prompt that opens with either. Typed, they would save the Mac's default for every new session.
- A lone `/word` is sent only when it is a command's exact name. The composer completes or refuses a partial name. The bot types only names on its built-in list, which a test keeps equal to `panel/web/src/lib/builtinCommands.ts`. Claude Code would run the menu's top entry for a partial name.
- The message box sends text and Enter as one guarded frame, and the agent refuses it while a dialog is open or before the session's first hook, because Enter would confirm the dialog's highlighted default. Telegram replies during a dialog get "Use the buttons above". A reply to a startup or usage-limit notice is never typed.
- A tool marker closes on its exact `call_key`. Only for tools whose input changes on the way (`AskUserQuestion`, `ExitPlanMode`) does core fall back to the oldest open marker of the same agent and tool.
- Marker ids are never reused in a session, so a stale button cannot answer a newer dialog. Answer buttons are offered and accepted only while exactly one marker is open.
- tmux targets are exact (`=cs-<id>:`), because a bare `cs-1` also matches `cs-12`.

**Routing and identity**

- The panel routes every agent frame by the machine id its socket resolved through `whoami`, never by a field of the frame. Every machine route touches only that machine's rows.
- The agent accepts keys only for sessions in its own map.

**Notifications**

- A notice is written in the transaction that records its trigger. Its dedupe key decides how often it can ever be sent: per event for repeatable notices, per generation for once-only ones, per boot for a restart, per outage for machine down and back.
- Telegram send failures are sorted by what they are about:
  - A chat that is gone (403, or 400 "chat not found") refuses that one delivery at once.
  - A failure about the row itself (any other 4xx except 429, or an unexpected error) counts. After 5 in a row the delivery is marked refused, so it cannot block the rows behind it.
  - A failure about the moment or the bot (transport errors, 5xx, 429, a bot-wide 401 or 404, a garbled 200) releases the lease without counting, so an outage never burns a row.
- Core decides at claim time whether a notice goes to a topic and what the topic is named. A topic Telegram or core refuses (Telegram 400, 403 or 429, core 404 or 409) sends the notice to the main chat on the same turn, and that never counts towards a refusal. Core down, a 5xx, a bot-wide 401 or 404 or a transport error while a topic is made or bound releases the row for a later turn. A deleted topic is made again at most once per send, and a failure in the new topic counts like any other send failure.
- Telegram's rate limit is paced per bot, across the poll and delivery loops. A 429 with a `retry_after` on any call (a notice, a topic call, the sweep, a screen edit or send from a press) holds every later call of that bot until the time passes. A held call does not reach Telegram: it fails at once as a 429 with the seconds left, so the delivery loop releases the lease without counting and waits them out, and a press is answered "Telegram is busy - try again in Ns". Only the answer to a press is never held, so the button stops spinning; getUpdates is not paced. A 429 with a `retry_after` while a topic is made holds the main-chat send too, so that notice is released and goes to its topic once the hold passes. A different bot starts with no hold.
- A delivery that was sent but whose acknowledgement failed stays claimed and is never released. Core takes back a lease after 300 s, so the worst case is one late second copy.
- Every `callback_data` is ASCII and under Telegram's 64-byte limit; each encoder asserts it.
- The words of every notice are made in core's builders and the watchdog's results, so Telegram and web push say the same thing.

**Components**

- telegram is stdlib only and has no database.
- One list of models, efforts and permission modes: `panel/web/src/lib/sessionOptions.ts`.
- Mixed versions are normal between a server release and each Mac's update. Core gates fork, worktree starts and worktree removal on agent 0.4.0 or later (`AGENT_FEATURES_VERSION`), and an unknown version counts as older. The Mac app turns a feature on only when `tether status` lists its command. Contract changes are additive and keep `"v": 1`.
- Owner-commanded watchdog starts never count toward the crash-loop fuse.
- The Mac app's disk image is built with `hdiutil`. Its deprecation warning is accepted, because this path passes notarization and Gatekeeper end to end.

## Trust boundaries

| Boundary | Who crosses it | What proves it | Details |
|---|---|---|---|
| Internet to browser paths | the owner's browser | a Cloudflare Access session, then the panel's own check of the Access assertion and the Origin | [security.md](security.md) |
| Internet to `/api/*` and `/ws/agent` | agents, watchdogs, joining Macs | a machine token bound to one machine, or nothing for the few public routes | [security.md](security.md) |
| panel and telegram to core | the two server fronts | the panel token and the telegram token, each with fixed scopes | [security.md](security.md) |
| telegram to the panel's internal listener | the bot | the telegram token, on the Docker network only | [security.md](security.md) |
| A Mac to Claude Code | every `claude` on the Mac | the hook's field allowlist; tmux sees no owner text | [security.md](security.md) |
| Tether.app to the agent | the menu bar app | argv and `--json` only; the app holds no token and makes no network request | [security.md](security.md) |
| The agent to root | remote access | `sudo -n /usr/bin/pmset -a disablesleep 0` or `1` only, allowed by `/etc/sudoers.d/tether`, which the app writes once | [security.md](security.md) |

## Data model

| Table | What it holds |
|---|---|
| `machines` | Paired Macs: name, state (`pairing`, `active`, `removed`), token hash, agent and cswap versions, boot time, roots, recent folders, accounts, the last `power` state, last heartbeat |
| `sessions` | One row per session: origin, folder, model, effort, mode, tmux name, pids, generation, state, open markers, end reason, report, worktree, fork source, schedule |
| `session_events` | Every accepted event, append-only, unique by `event_id` |
| `machine_commands` | `start`, `stop`, `resume`, `switch_account`, `list_dir`, `worktree_remove`, with status and result |
| `notifications` | The outbox: title, text, quote, buttons, dedupe key, kind, thread, push lane stamps |
| `notification_deliveries` | One row per notice and chat: the Telegram lease, delivery, suppression and refusal |
| `telegram_bot` | The one bot row, with the encrypted token |
| `telegram_chats`, `telegram_link_codes` | Linked private chats and their one-time link codes |
| `telegram_prompts` | "Other..." force-reply prompts, per chat and message |
| `telegram_topics` | The Telegram topic of a session in each linked chat: ids only |
| `telegram_settings` | Quiet hours and the level per kind |
| `join_requests` | Connect requests from Macs without a code |
| `watchdog_heartbeat`, `watchdog_commands`, `watchdog_events` | The watchdog's beat, its owner commands and its ledger |
| `push_subscriptions` | Browsers that receive web push |
| `schedules`, `schedule_runs` | Scheduled starts and one row per due |

## Glossary

- **Platform session.** Started by the panel, Telegram or a schedule. It runs in the agent's tmux and has chat, a terminal and input.
- **Local session.** Started by `tether run` in a terminal, or by plain `claude` with the `tether install --alias` alias. It is registered with core and opened in the agent's tmux like a platform session.
- **External session.** A plain `claude` started by hand outside Tether. Tether sees it through the hook and shows its chat read-only.
- **`cs-<id>`.** The tmux session name of a platform or local session on the private `wm` socket. `<id>` is core's session id.
- **Generation.** A counter on a session that each resume increments. Events and snapshot entries of an older generation change nothing.
- **Marker.** An open dialog or wait that core tracks on a session row (permission, question, elicitation, notify, ask, startup, quota).
- **Display state.** The state the fronts show. It is the stored state, except that a live session on an offline machine reads "unknown - machine offline", and on a Mac asleep "unknown - machine asleep".
- **Writer claim.** The one keyboard per session. A browser socket or the bot's input call holds it, and it lapses after 60 s without keystrokes.
- **Front.** The panel or the telegram service: a server app with its own token to core.
- **Spool.** The agent's append-only files of hook records, waiting for the forwarder.
- **Outbox.** Core's `notifications` table, read by two independent consumers: Telegram deliveries and web push.
- **Topic.** A session's own Telegram forum topic in the bot's private chat. Not a thread.
- **Thread.** The rows of one multi-step action, shown as one Telegram message edited in place.
- **Alive file.** `agent.alive` in the agent's state folder, touched only while every daemon thread makes progress.
- **Crash-loop fuse.** `agent.crashloop`: set after 5 agent starts in 10 minutes. While it is set, a starting agent exits 0 at once, so launchd stops restarting it. An owner start (panel, Telegram, the Mac app or `tether ctl start`) clears it.
- **Launcher.** `agent-launcher` inside Tether.app, the signed program the LaunchAgents start the agent and watchdog through.
