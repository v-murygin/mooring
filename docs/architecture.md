# Architecture

Mooring runs and watches coding agent sessions (Claude Code, Codex, Hermes, agy and OpenCode) on the owner's Macs from a web panel and a Telegram bot. This page shows the parts, how one session's data moves between them, and the rules the code keeps. How a session lives is in [sessions.md](sessions.md); tokens, Access and what is never stored are in [security.md](security.md); the wire formats are in [reference/protocol.md](reference/protocol.md).

## System context

```mermaid
flowchart LR
  owner(["Owner<br/>browser, phone, Mac"])
  subgraph mooring ["Mooring"]
    server["Server apps<br/>core, panel, telegram"]
    macs["Each paired Mac<br/>agent, watchdog, Mooring.app"]
  end
  access["Cloudflare Access"]
  tgapi["Telegram Bot API"]
  pushsvc["Browser push services"]
  agents["Agent CLIs on each Mac<br/>Claude Code, Codex, Hermes, agy, OpenCode"]
  cswap["cswap<br/>Claude accounts"]
  github["GitHub<br/>releases"]

  owner -- "panel, signed in" --> access --> server
  owner -- "chats with the bot" --> tgapi
  server -- "long poll, send, edit" --> tgapi
  server -- "Web Push" --> pushsvc --> owner
  macs -- "HTTPS and one websocket,<br/>machine token" --> server
  macs -- "each agent's protocol in tmux,<br/>Claude hooks and transcripts" --> agents
  macs -- "list, switch, run" --> cswap
  owner -- "menu bar app" --> macs
  macs -- "agent install, app update" --> github
```

- **One owner.** Every linked Telegram chat and every signed-in browser has the owner's full control. There are no other users and no roles.
- **Account and project agnostic.** Mooring drives whatever agents and accounts a Mac has, in any folder: Claude's accounts through cswap, Codex's through its home folders. It calls cswap and never reimplements it.
- **The Macs dial out.** No Mac accepts a connection. Each agent reaches the server over HTTPS and holds one outbound websocket.

## Containers

```mermaid
flowchart TB
  subgraph browser ["Browser or installed web app"]
    spa["Mooring Panel SPA<br/>React, panel/web"]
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
    app["Mooring.app<br/>menu bar controller"]
    launcher["agent-launcher<br/>inside Mooring.app"]
    agent["mooring agent<br/>daemon"]
    wd["mooring watchdog"]
    tmux["tmux -L wm<br/>cs-ID panes: bridge and the agent CLI"]
    hook["mooring hook<br/>spool files, external sessions"]
  end

  spa -- "/_api/*, /ws/session/:id, /ws/shell/:id" --> acc --> panel
  panel -- "panel token" --> core
  tg -- "telegram token" --> core
  tg -- "prompts and answers: /internal/*" --> panel
  core --> pg
  agent -- "/api/machine/*, machine token" --> core
  wd -- "/api/machine/watchdog/*" --> core
  agent -- "/ws/agent, machine token" --> panel
  agent --> tmux
  tmux -- "protocol over the bridge socket" --> agent
  hook -- "spool lines" --> agent
  app -- "runs mooring --json,<br/>reads status files" --> agent
  launcher -. "launchd starts" .-> agent
  launcher -. "launchd starts" .-> wd
```

| Container | Runs as | Talks to | Holds |
|---|---|---|---|
| core | Python stdlib `ThreadingHTTPServer` plus a scheduler thread, `psycopg` and `cryptography` | Postgres | Every durable fact: machines, sessions, events, commands, the notification outbox, schedules, the Telegram bot and chats |
| Postgres | Postgres 17 | core only | The schema in [db/schema.sql](../db/schema.sql) |
| panel | FastAPI and uvicorn | core (HTTP), each agent (websocket in), browsers, push services | Nothing durable: socket registrations live in memory |
| telegram | Python stdlib only, three threads | core, the panel's internal listener, Telegram | Nothing durable; it follows core's bot config |
| agent | `mooring agent`, a LaunchAgent in the owner's GUI session | core, the panel, tmux, cswap, git | The spool, offsets, the bridge sockets, attachments and status files under the agent's state folder |
| watchdog | `mooring watchdog`, a second LaunchAgent | core, launchctl | `watchdog.json` and its own markers |
| Mooring.app | SwiftUI menu bar app | the `mooring` CLI and two status files, never the server | Its own preferences, and on Apple silicon the built-in agent in `Contents/Resources/agent` |

The server apps, their ports and domains are set up as in [deploy.md](deploy.md). Every environment variable is in [reference/configuration.md](reference/configuration.md).

### Inside a Mac

Every agent is driven through one contract: an adapter speaks its protocol, and a registry entry and a profile hold what differs.

```mermaid
flowchart LR
  subgraph mac ["A Mac"]
    subgraph pane ["tmux -L wm, cs-ID"]
      bridge["bridge<br/>owns the agent process"]
      cli["agent CLI<br/>claude -p, codex app-server,<br/>hermes acp, agy acp, opencode acp"]
    end
    daemon["mooring agent<br/>adapter per session"]
    spool[("spool")]
    hook["mooring hook<br/>external sessions"]
  end
  core["core"]
  panel["panel relay"]

  bridge -- "stdio" --> cli
  daemon -- "unix socket 0600" --> bridge
  daemon -- "agent.* events" --> spool --> core
  hook --> spool
  daemon -- "chat items" --> panel
  panel -- "prompt, decide, interrupt, mode, model" --> daemon
```

- **Bridge** (`wm_agent.bridge`). The first and only process a pane starts. It reads and deletes the 0600 launch spec, starts the agent CLI as its child with the spec's argv, folder and environment, and serves the child's stdio on a unix socket. It knows no protocol: it moves lines.
- **Adapter** (one per protocol, in the daemon). It speaks the agent's protocol over the bridge socket and turns it into events and chat items, and turns the owner's commands into protocol messages. It is pure: it takes lines and commands and returns the lines to write, the events, the acks and the chat updates, and the runtime owns the sockets, the clock and the spool. There are three: `claude` (stream-json), `codex` (the app-server's JSON-RPC) and `acp` (the Agent Client Protocol, for Hermes, agy and OpenCode).
- **Registry** (`adapters/registry`). One entry per agent: its adapter, its launch (argv, environment, the names it removes), its capabilities, the Mooring modes it keeps, its model probe and its history reader. The runtime, the commands, the catalog and the chat look an agent up there and name none themselves, and every session map entry names its agent. An agent name matches `^[a-z][a-z0-9-]{0,31}$`. Core keeps no list of agents: an agent is valid on a Mac when that Mac's heartbeat `agents` lists it, with the `modes` and `capabilities` of its entry, and core refuses a start for an agent the Mac does not list (`agent_not_reported`).
- **Profile** (`adapters/acp_profiles`). The data of one ACP agent: the program and its arguments, the version command and the minimum version, the environment to set and to strip, the config option value each Mooring mode sets, the permission file each mode starts an agent with when the agent reads its permissions at start (OpenCode), whether it asks before shell commands (`gates_commands`), whether it lists slash commands, its sign-in arguments and the terminal command that reopens a session by id. A profile holds no code: what needs code belongs to the ACP adapter, for every profile.
- **tmux** is only the supervisor. A session's processes outlive a restart of the Mooring agent, launchd and an update, and the snapshot, generation and reconcile logic keeps working. Nobody types into these panes and nobody streams them.

### The bridge

- **Socket.** `<state>/b/<session id>.sock`, in a 0700 folder, mode 0600, one client at a time: a second client is dropped. The agent refuses to start a session whose socket path would reach macOS's 104-byte limit (`socket_path_too_long`).
- **Sequence numbers.** Every line the child writes gets the next number of its generation. The bridge keeps the lines the client has not acknowledged, up to 8 MiB counted with a small overhead per line, and replays all of them in order when a client connects. The runtime acknowledges a number once the events of that line are in the spool, holding back the lines a restarted runtime must see: the last line, a running turn, a request the agent waits on, and every line until the agent answered `initialize`. The bridge also remembers, in memory and by id only, the requests a client answered with a `control_response` while the request's line may still be replayed, and names them in the `hello` as `answered`, so a replayed request that was answered is neither held nor answered again.
- **Overflow.** The bridge keeps the newest lines and sends a `gap` with the last number lost. The runtime logs it and goes on: the lines lost make no events.
- **Identity.** The pane pid is the bridge's pid. The `hello` carries the child's pid and start time, and an `exit` message its exit status and signal. After the child exits the bridge waits until the client has acknowledged every line, at most 60 s, then exits with the child's status (128 plus the signal for a child a signal ended), so the heartbeat snapshot and `end_session` keep working.
- **Restart of the Mooring agent.** The bridge and the agent CLI keep running. The daemon adopts every live session on start, reconnects to its socket and resumes from the replay. A reboot ends sessions (`rebooted`).
- **Startup.** A session whose agent has not answered the adapter's first request (`initialize`) 30 s after a start or resume gets the `startup` marker: "`<Agent>` did not start on `<Mac>`. Check that it is signed in there." It has no buttons; Stop ends the session.
- **Stop.** The adapter's `shutdown` writes the protocol's own last lines (`session/cancel` and the cancelled answers for an ACP agent, nothing for Claude and Codex), then the runtime closes the agent's input. After that close the bridge sends SIGTERM to the child's process group at 5 s and SIGKILL at 15 s. A stop that carries `handoff` (Continue on the Mac) is the same stop, and the agent then keeps the handoff record.

Parts of the adapters are ported from herder and happy; [agent/THIRD_PARTY.md](../agent/THIRD_PARTY.md) names each source, commit and license.

## Routing

- **One host.** The panel owns the host root. Core's route is the `/api` path prefix with "keep paths as-is", so `/api/health` reaches core as `/api/health`, and the longer `/api` rule outranks the panel's root route.
- **Two kinds of caller.** Browser paths (`/_api/*`, `/ws/session/*`, `/ws/shell/*`, `/sw.js`, the SPA routes) sit behind Cloudflare Access. Machine paths (`/api/*` and `/ws/agent`) bypass Access and authenticate with bearer tokens. A browser path never moves under `/api/*`.
- **The panel's internal listener** (port 8001) is in no domain. telegram reaches it only as `http://wm-panel:8001` on the Docker network. Network aliases are `wm-core` and `wm-panel`.

## Codemap

Names, not links: search for them. Each component's README has its run and test commands.

### core (`core/wm_core`)

- `main` validates the environment, applies `db/schema.sql` with a boot retry, then starts the HTTP server and the scheduler thread.
- `http` is the router and the server: one `dispatch`, a body cap, route scopes. `auth` turns an `Authorization` header into a principal with scopes.
- `machines` handles pairing, machine tokens, heartbeats and renames. `joins` handles connect requests without a code.
- `commands` is the machine command queue: insert, the long-poll claim, results, expiry.
- `sessions` holds the session rows and routes, the one guarded `end_session`, and the reconcile against heartbeat snapshots. Its `register` attaches the next hand-started run of a handed-over conversation to the same row.
- `handoff` is Continue on the Mac: the handoff `stop`, the request that waits for the turn's end, and the command to copy.
- `events` ingests spooled events: hook records of external sessions and the agent's `agent.*` events of platform sessions. `states` is the pure state machine: one event in, one effect out. `answers` consumes a marker once and returns the protocol's answer: a decision, or a whole answer to a question.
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
- `ws` authenticates both socket routes. `relay` connects agents to browsers: chat frames, prompts, decisions, interrupts and mode and model changes with their acks, queries, history and uploads. `presence` reports to core the sessions a browser is actively watching.
- `internal` is the listener for telegram's prompts, decisions, interrupts and History reads. `push` and `webpush` are the Web Push sender (RFC 8291 payloads, RFC 8292 VAPID).
- `panel/web/src`: `routes` (Sessions, Session, New session, Machines, Schedules, Settings, Health), `components`, `chat` (the chat item store and its rendering), `api` (one module per core area) and `lib`. `lib/sessionOptions.ts` is the one list of permission modes; every model and effort picker reads the Mac's own list through `lib/agentModels.ts`. Design rules live in [panel/web/DESIGN.md](../panel/web/DESIGN.md).

### telegram (`telegram/wm_telegram`)

- `main` starts three workers: the poll loop (`bot`), the delivery loop (`delivery`) and the config loop (`holder`), and touches its alive file while all three turn.
- `bot` and `nav` hold the screen-based UI: a button edits the screen it is on, a command sends a fresh screen. `nav` encodes every `callback_data`.
- Screens: `home`, `sessions_view`, `machines_view`, `schedules_view`, `settings_view`, `history`, `newsession`, `lists`, `ui`.
- `rich` builds the rich form of a screen (rich HTML for `sendRichMessage`) beside its plain text; the session and machine cards and lists have one. `ui` sends and edits a screen rich, keeps the kind of the message it edits, and sends the plain text when Telegram refuses; a 404 to `sendRichMessage` turns rich off for that bot. Notices stay plain.
- `replies`, `prompts`, `answer_buttons` and `actions` turn the owner's replies and presses into answers and prompts. `panel_input` calls the panel's internal route. `link` handles chat linking.
- `core` is the client for core. `tgapi` is the client for Telegram, with one pacer per bot that every call goes through (see Notifications).
- `topics` makes a session's topic, binds it in core and makes it again when the owner deleted it. The delivery loop also sweeps, when idle, the topics of archived sessions: it deletes each and acks to core. A 429 on that cleanup holds the bot like any other call. This is no new worker, so the service still runs three threads.

### agent (`agent/wm_agent`)

- `cli` is the `mooring` entry point (also installed as `wm`). It imports a subcommand's module only when that subcommand runs. Subcommands: [reference/cli.md](reference/cli.md).
- `assemble` wires the daemon. `daemon` runs the claim loop, the heartbeat, the pane monitor and the alive rule. `channel` is the one websocket to the panel. `agents_probe` asks each agent for its models with the agent's own probe (Claude: an `initialize` with no prompt) at start and after an update, for the heartbeat's `agents`. `cswap` reads the accounts and builds the `cswap run` prefix of a session pinned to an account.
- `adapters/registry` names each agent's adapter, launch (argv, environment and the names it removes), capabilities, modes, probe and history reader; the runtime, `commands`, `argv`, `agents_probe` and `chat` look an agent up there, and every session map entry, like its pane (`@wm_agent`), names its agent. Claude, Codex, Hermes, agy and OpenCode are in it. `adapters/acp_profiles` holds one data-only profile per ACP agent (program, environment to set and strip, modes as config option values, OpenCode's permission file per mode, whether it gates commands, its sign-in argv and the terminal command that reopens a session by id); one `adapters/acp` adapter runs every ACP agent with its profile, and tells the agent it has no file system and no terminal of Mooring's to use. `agents_probe` asks an ACP agent for its models with an `initialize` and an empty `session/new` through `oneshot`. `adapters/codex_launch` runs `codex app-server` in the session's account folder (`CODEX_HOME`, from `codex_homes`) and asks it for the models through `oneshot`; `codex_accounts` reads each folder's account and limits every 5 minutes on its own thread, and the heartbeat's `accounts` joins them to cswap's.
- `commands` runs machine commands. `argv` validates a start or resume against the agent's capabilities and modes, and builds the `claude -p` command line. `tmux` is the only tmux surface. `bridge` is the first process in a pane: it owns the agent's process (`claude -p`, `codex app-server`, an ACP agent's `acp`) and serves its stdio on a socket. `adapters/jsonrpc` is the line codec of Codex and the ACP agents, `oneshot` a short-lived JSON-RPC child (one at a time per Mac, 20 s at most) for the probes, the Codex accounts and Codex history, and `adapters/classify` names a failed turn's error class from its message when the agent gives no code. `runtime` connects to each bridge, feeds lines to the adapter of the session's agent (`adapters/claude` for Claude, `adapters/codex` for Codex, `adapters/acp` with the agent's profile for Hermes, agy and OpenCode), spools its events, hands its chat items to `chat`, writes the adapter's last lines (an ACP agent's `session/cancel` and its cancelled requests) when it stops a session and closes the agent's input only after them, once the bridge is connected and greeted, and sends the agent the owner's prompts, decisions, interrupts and mode and model changes. `shell` runs the machine shell: a tmux client on a pty the agent owns, attached to the `machine-shell` session.
- `hook` is the global Claude Code hook, for external sessions. `spool` and `forwarder` carry its records and the runtime's events to core. `attribution` decides which session a record belongs to. `external` tracks sessions started outside Mooring, by generation.
- `handoff` moves a conversation between the panel and the Mac: it stops a hand-started `claude` for Continue in panel, keeps the handoff record after Continue on the Mac, and runs `mooring continue`.
- `chat` sends a viewer chat items through the history reader of the session's agent (`chat_frames`): a replay, then the runtime's live items or what the reader still owes. Claude's reader (`chat_claude`) replays and tails the transcript; Codex's (`codex_history`) asks the running session's adapter for `thread/read` (`Runtime.history_for`), or a one-shot `codex app-server` in the session's home for a thread no process runs, and has no tail. An ACP agent's (`acp_history`) asks the running session's adapter for the items it made, or runs a one-shot `<agent> acp` with `session/load` in the session's folder for a session no process runs. `history` lists Claude's transcripts and, through `codex_history.Threads`, each Codex home's `thread/list`. `adapters/claude_items` makes Claude's items from transcript entries and stream-json lines alike, `adapters/codex_items` Codex's from its `item/*` notifications and `thread/read` alike, `adapters/acp_items` an ACP agent's from its `session/update` notifications, and `chat_items` holds the format. `transcript` reads Claude Code's transcripts.
- `queries`, `gitinfo` and `folders` answer the panel's read-only questions (Changes, files, folders); the `commands` query reads the live session's slash commands from the runtime. `attachments` receives uploads. `worktrees` and `git` handle session worktrees.
- `watchdog`, `fuse`, `ctl`, `control_lock` and `launcher` keep the daemon alive and controllable. `install` writes the hooks and the LaunchAgents from `templates/`.
- `status_cli`, `localstatus`, `statefile`, `doctor`, `tools`, `config_cli`, `accounts_cli`, `machine_cli`, `pairing` and `join` are the local contract the Mac app uses.
- `prs` reads each live session's pull request with `gh` for the heartbeat.
- `keepawake` and `power` hold the Mac awake while sessions run; `lidguard` holds `SleepDisabled` for remote access; `power.sleep_state` reads the heartbeat's `power`; `bundle` links `mooring` and `wm` to the built-in agent.

### Mac app (`mac/`)

- `Mooring/` is the app target: scenes and views only.
- `WMKit/Sources/WMKit` is a Swift package with the contract models (`Contract`), the `mooring` client (`Client`), the logic (`Logic`), self-update (`Update`), signature checks (`Signing`), the remote access permission (`Lid`) and the Login Items status (`Launcher`).
- `WMKit/Sources/AgentLauncher` is the signed `agent-launcher` that launchd starts.
- `Contract/` holds JSON samples of the CLI's answers, the two status files and `gh release view`. The agent's tests and the Swift tests both read them, so the two sides cannot drift.
- **Tools by group.** `mooring tools` rows carry a `group` (`agent`, `accounts`, `system`, `helper`). `Logic/AgentListRows` makes the Settings > Agents list from the `agent` rows, then the owner's `custom_agents`, so an agent the app does not know yet still lists there. `Logic/ToolGroups` sections Settings > Tools by the rest: Tools leaves out `agent` and `accounts` (cswap, which is on Claude Code's page), and a row of a group the app does not know goes under Helpers. Install, update and sign-in commands come from the agent's fixed catalog, never from the app.
- **Accounts per agent.** `status.json` carries `agents` (version, signed in, models, minimum version) and `accounts` for every agent, and `cswap` for cswap's own read. `Logic/AccountsDisplay` and `MenuRows` group the accounts by agent, Claude first; only Claude's rows switch. `Logic/CodexHomesEdit` edits `codex_homes`, written through `mooring config set`.
- **Doctor and sign-in.** The doctor's checks per agent come from the registry; a fix is `tool:<agent>` (Install), `tool:<agent>:update`, `signin:<agent>:<id>` or `open_settings:agents:<agent>`. Sign In writes `wm-signin-<agent>-<id>.command` (`Logic/SignInTerminalFile`), which holds only the path of `mooring`, an agent name from the registry and an integer, and opens it with Terminal.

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
  participant T as bridge and the agent CLI
  participant G as telegram

  B->>P: POST /_api/sessions
  P->>C: POST /api/sessions (panel token)
  C->>C: session row "starting", start command "pending"
  A->>C: POST /api/machine/commands/claim?wait=25
  C-->>A: the start command
  A->>T: launch spec, then tmux new-session cs-ID
  A->>C: command result (pane pid)
  A->>T: prompt over the bridge socket
  T->>A: protocol lines, agent.* events in the spool
  A->>C: POST /api/machine/events (batch)
  C->>C: states.apply_event, notices in the same transaction
  A->>C: heartbeat every 15 s with the tmux snapshot
  B->>P: open /ws/session/ID
  A->>P: chat frames on /ws/agent
  P-->>B: frames for that session
  G->>C: POST /api/outbox/claim
  C-->>G: one delivery
  G->>C: delivered, with the Telegram message id
```

1. **Start.** The panel's shim forwards the request with the panel token. Core writes the session row and a `start` row in `machine_commands` in one transaction.
2. **Claim.** The agent's claim loop long-polls core (`wait` up to 25 s). It claims the oldest pending command that is still inside its 60-second TTL.
3. **Launch.** The agent builds the agent's argv from its registry entry's launch, writes it with the folder and environment into a 0600 launch spec, and opens `cs-<id>` on its private tmux socket in one tmux call. The pane runs `python -I -m wm_agent.bridge <spec>`, which reads and deletes the spec, starts the agent CLI (`claude -p`, `codex app-server`, an ACP agent's `acp`) with pipes and serves its stdio on `<state>/b/<id>.sock`; the pane pid is the bridge's pid. The agent's runtime connects to that socket and starts the adapter with the prompt, which writes its first lines. tmux never sees owner text.
4. **Events.** The runtime turns the agent's protocol into `agent.*` events (identified, turn started and ended, approval, question, resolved, mode, model, usage) and spools them; the global hook does the same for every `claude` started by hand, with one allowlisted line per hook event, and writes nothing for a bridged one. The forwarder posts batches to core, and core deduplicates them by `event_id`. Core applies each event to the session's state and writes any notice in the same transaction.
5. **Heartbeat.** Every 15 s the agent sends its tmux snapshot, boot time and `power` state, and, when they changed, its accounts (one list for every agent) and the agents it reports with their models, modes and capabilities (`agents`), which every start is checked against. Core reconciles: it promotes a listed pane, ends a dead one, and ends a session missing from two snapshots in a row.
6. **Watching.** The browser opens one socket per session. The agent streams chat items, made from the live session or its transcript, up its websocket: a replay of the transcript first, then the runtime's live items, with the requests still open and the facts the runtime published so far, or the transcript's tail for a session the runtime does not run. The panel forwards them by the machine id that socket proved.
7. **Input.** A browser sends a prompt, a decision, an interrupt, a mode or a model with an ack id. The panel checks it and rebuilds it as one frame to the agent; the runtime writes it to the agent as a protocol message and acks. An answer to a marker is consumed in core first, which returns the request id and the decision the agent sends.
8. **Notices.** The telegram service leases one delivery at a time, sends it and reports the message id back. A report whose quote was cut comes with its full summary, which the bot sends after it as a file. The panel's push sender leases the same notice on its own lane and pushes it to every subscribed device.
9. **End.** A dead pane in a snapshot, or the agent's own `wm.ended` event, ends the session once, through `end_session`.

Two streams leave an adapter, and they never mix:

- **Events go to core through the spool.** They are `agent.*` records with allowlisted fields only: names, ids, labels, hashes and states, never a prompt, a message, a command line, a diff or a tool's output. A record's `event_id` is `uuid5(EVENT_NAMESPACE, "<session>-<generation>-<bridge sequence>-<n>")`, `n` being the event's index among those one line produced, so a replay after a restart writes the same ids and core's `ON CONFLICT (event_id)` drops the copies. An event a command makes, with no line behind it, gets a random id.
- **Chat items go over the agent socket to the one viewer that attached.** They are never stored, never logged and never sent to core or Telegram. The agent reads past items from where the agent keeps them and makes the same items the live stream makes: Claude's transcript (for platform and external sessions alike), Codex's `thread/read`, an ACP agent's `session/load` replay. History is read live and never stored. Live items come from the adapter's own stream (Claude's stream-json messages, Codex's `item/*` notifications, ACP's `session/update`), which the runtime hands to the chat service after it spooled the line's events. The format is in [reference/chat-items.md](reference/chat-items.md).

Hook records of external sessions keep their own types, and core treats a type as a hook record only when it starts with none of `wm.`, `agent.` and `core.`. Claude runs the global hooks inside `claude -p` too, so the bridge starts the child with `WM_BRIDGED=1`, and `mooring hook` and `hook_fast.sh` exit at once when it is set; otherwise every platform session would register a second, external row.

The details of each step are in [sessions.md](sessions.md).

## Invariants

These rules are easy to break and hard to see in any one file.

**Data**

- Only core talks to Postgres. telegram, the panel and the agent reach it over HTTP, so every state change has one writer.
- The schema is additive and idempotent. Core applies `db/schema.sql` on every start, against production data. A new column is an `ALTER TABLE ... ADD COLUMN IF NOT EXISTS` at the end of the file, and a deployed `CREATE` body is never edited.
- `session_events` and `watchdog_events` are append-only.
- Silence moves nothing. Offline and asleep are computed at read time from `last_seen_at` and the last `power`, and never stored. A null snapshot (tmux could not be listed) moves no row.

**Commands and input**

- Machine commands are argv templates on the agent. Owner text never enters an argv: a prompt or a resume message reaches the agent as a protocol message on its stdin, one JSON string inside the protocol. It never reaches a shell, and it never becomes a tmux argument.
- The machine shell is the one place where the owner's keys reach a shell: as bytes on a pty the agent owns, never as an argv item or a tmux argument. Inside that shell, `TMUX` points at Mooring's private tmux server, so a bare `tmux` command there acts on Mooring's sessions.
- A command is claimed once and answered once; it is never offered again and has no attempts. A command left pending for 60 s is `expired`. A claimed command with no result in time is `failed`: 90 s for `start`, `resume`, `stop` and `switch_account`, 60 s for `worktree_remove`, 15 s for `list_dir`. A late result is stored in `late_result` and changes nothing.
- A resume keeps the conversation id: `claude -p ... --resume <id>`. A fork makes a copy: `claude -p ... --resume <source> --fork-session --session-id <new>`. A fork from a chosen message resumes a copy the agent cut from the source's transcript: `claude -p ... --resume <new>`. The message or prompt is the first input. A fork may run while its source runs.
- A handoff keeps the conversation one row. Continue in panel is a `resume` carrying the hand-started process's pid and start time; the agent stops that process only after checking both and that it runs a `claude`, and never signals a reused pid. Continue on the Mac is a `stop` carrying ids only (the agent, the conversation's id, the folder and the account); its end reads `handed_off`, and the next hand-started run of the same `agent_session_id` on the same Mac attaches to the row as its next generation. Every command Mooring shows or writes for it (`mooring continue <id>`, the agent's own resume command such as `claude --resume <uuid>`, Mooring.app's `.command` file) holds only ids and the path of `mooring`.
- A mode or model change on a running session is live where the agent's `live_mode` and `live_model` capabilities say so: a `mode` or `model` frame, the protocol's own message (Claude's `set_permission_mode` or `set_model`), and `agent.mode` or `agent.model` once the agent accepted it. A Claude effort change (`live_effort` is false there), and going on as another account for a session pinned to one, is a confirmed restart: stop, wait for the end, then resume with the new value. Neither front types `/model` or `/effort`, with or without words after them, and core refuses a prompt that opens with either. Typed, they would save the Mac's default for every new session.
- The composer completes or refuses a partial `/word`; the bot sends a lone `/word` as a prompt like any other.
- A prompt is one frame. Before the agent answered its first request (`initialize`) the agent acks it `busy`; during a turn the prompt is held for the turn's end and the ack is `queued`, so each prompt is one turn (Claude reads it then; an ACP agent's adapter holds one and acks another `busy`), except that Codex takes it into the running turn (`steered`). An open request is answered by a decision, never by a prompt: Telegram replies while one is open get "Use the buttons above", and a reply to a startup notice is never sent.
- A tool marker closes on its exact `call_key`. Only for tools whose input changes on the way (`AskUserQuestion`, `ExitPlanMode`) does core fall back to the oldest open marker of the same agent and tool.
- Marker ids are never reused in a session, so a stale button cannot answer a newer dialog. Answer buttons are offered and accepted only while exactly one marker is open.
- tmux targets are exact (`=cs-<id>:`, `=machine-shell:`), because a bare `cs-1` also matches `cs-12`.

**Adapters**

- One turn at a time: `agent.turn_started` comes before any approval or question of that turn, and `agent.turn_ended` after them. Core's state machine relies on it and does not derive it again.
- A turn's end closes every marker it opened (core clears the markers on `agent.turn_ended`), so a late button never answers a dead request.
- A `request_id` is never reused in a session. Core takes an `agent.approval` or `agent.question` whose `request_id` already has an open marker as the same request.
- A session ends through `wm.ended`, which the agent writes when the pane dies, as every session does. The bridge exits with its child's status, so there is no `agent.exited`.
- An event carries only the allowlisted fields of its type. A line replayed after a restart makes the same events with the same ids.

**Routing and identity**

- The panel routes every agent frame by the machine id its socket resolved through `whoami`, never by a field of the frame. Every machine route touches only that machine's rows.
- The agent accepts a prompt, a decision, an interrupt, a mode or a model change only for sessions it runs; any other gets `not_mapped`.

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
- No front keeps a list of models or efforts: they come from the Mac's `agents` report. The permission modes are one list per front, with Mooring's six names (`panel/web/src/lib/sessionOptions.ts` in the web app).
- Mixed versions are normal between a server release and each Mac's update. Core gates fork, worktree starts and worktree removal on agent 0.4.0 or later (`AGENT_FEATURES_VERSION`), and an unknown version counts as older. Live mode and model, queued prompts and the `/` list from Claude have no version gate of their own: core refuses a start or resume on a Mac whose agent has not reported its models (`agent_not_reported`), and an agent from before the heartbeat's `agents` never does, so a platform session always runs on an agent that has them. The Mac app turns a feature on only when `mooring status` lists its command. Contract changes are additive and keep `"v": 1`.
- Owner-commanded watchdog starts never count toward the crash-loop fuse.
- The Mac app's disk image is built with `hdiutil`. Its deprecation warning is accepted, because this path passes notarization and Gatekeeper end to end.

## Trust boundaries

| Boundary | Who crosses it | What proves it | Details |
|---|---|---|---|
| Internet to browser paths | the owner's browser | a Cloudflare Access session, then the panel's own check of the Access assertion and the Origin | [security.md](security.md) |
| Internet to `/api/*` and `/ws/agent` | agents, watchdogs, joining Macs | a machine token bound to one machine, or nothing for the few public routes | [security.md](security.md) |
| panel and telegram to core | the two server fronts | the panel token and the telegram token, each with fixed scopes | [security.md](security.md) |
| telegram to the panel's internal listener | the bot | the telegram token, on the Docker network only | [security.md](security.md) |
| A Mac to Claude Code | every `claude` on the Mac | the hook's field allowlist; the adapter's event allowlist; tmux sees no owner text | [security.md](security.md) |
| Mooring.app to the agent | the menu bar app | argv and `--json` only; the app holds no token and makes no network request | [security.md](security.md) |
| The agent to root | remote access | `sudo -n /usr/bin/pmset -a disablesleep 0` or `1` only, allowed by `/etc/sudoers.d/mooring`, which the app writes once | [security.md](security.md) |

## Data model

| Table | What it holds |
|---|---|
| `machines` | Paired Macs: name, state (`pairing`, `active`, `removed`), token hash, agent and cswap versions, boot time, roots, recent folders, `accounts` (one list for every agent), `agents` (what the Mac reported per agent: version, signed in, models and their efforts, default model, `modes`, `capabilities`, minimum version and whether the installed one is below it, and for Claude the automatic account switch state `auto_switch`; null until the first heartbeat that carries it), the last `power` state, last heartbeat |
| `sessions` | One row per session: `origin` (`platform` or `external`), `agent`, folder, model, effort, mode (Mooring's names), `account` (the number of an account of the session's agent: the cswap number for Claude, the `codex_homes` folder for Codex; null for the agent's default: the Mac's active Claude account, Codex's first home), `agent_session_id`, `capabilities` (as `agent.identified` reported them), tmux name, pane pid, `agent_pid` and its start, generation, state, open markers, end reason, report, worktree, fork source, schedule |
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
| `schedules`, `schedule_runs` | Scheduled starts (with the `agent` and the `account` each run starts on) and one row per due |

The names say what a field is for, whichever agent it belongs to; nothing in the schema, the API, the spool, the socket or the fronts is named after Claude except what is Claude's own (`cswap_version`). Notes on the columns:

- `agent` is the agent kind, `agent_session_id` the conversation's id as the agent names it (a UUID for Claude, whose ids Mooring picks; any other agent's id matches `^[A-Za-z0-9_.:][A-Za-z0-9_.:-]{0,127}$`), and `capabilities` the flags the session was identified with.
- `agent_pid` and `agent_pid_start` identify the hand-started process of an `external` session. A `platform` session is identified by its pane (`pane_pid`, the bridge's pid), and its agent process is the bridge's child.
- A marker carries the `request_id` of the request it waits on, inside the `markers` JSON; there is no column.
- `start` and `resume` commands carry `agent`. The agent refuses a command without one, or for an agent it does not run (`missing_agent`, `unknown_agent`), and core refuses a start for an agent the Mac's `agents` does not list.

## Glossary

- **`platform` session.** Started by the panel, Telegram or a schedule, for any agent (Claude, Codex, Hermes, agy, OpenCode). Mooring runs it: the agent runs headless behind a bridge in the agent's tmux, speaks its protocol, and Mooring starts, prompts, answers, interrupts and stops it. It has chat and no terminal; the machine shell covers what needs one.
- **`external` session.** A plain `claude` started by hand outside Mooring: a terminal, Claude Code Desktop or an IDE. Mooring watches it through the hook (state, chat read-only, notices); its needs-input notices still reach Telegram and are answered where the session runs. Continue in panel turns it into a `platform` session on the same row.
- **`cs-<id>`.** The tmux session name of a platform session on the private `wm` socket. `<id>` is core's session id.
- **Generation.** A counter on a session that each resume, and each attach of a hand-started run to a handed-over row, increments. Events and snapshot entries of an older generation change nothing.
- **Handoff.** Moving one conversation between the panel and the Mac: Continue in panel (external to platform) or Continue on the Mac (platform to external, through the `handed_off` end and the handoff record).
- **Marker.** An open request or wait that core tracks on a session row (permission, question, elicitation, notify, ask, startup, quota).
- **Display state.** The state the fronts show. It is the stored state, except that a live session on an offline machine reads "unknown - machine offline", and on a Mac asleep "unknown - machine asleep".
- **Bridge.** The first process in a platform session's pane. It owns the agent's process (`claude -p`, `codex app-server`, an ACP agent's `acp`) and serves its stdin and stdout on `<state>/b/<id>.sock`, with a replay window, so an agent restart loses no line.
- **Adapter.** The translation of one protocol into Mooring's events, chat items and acks, and of the owner's commands into protocol messages: `adapters/claude`, `adapters/codex` and `adapters/acp`, each made per session by an entry of `adapters/registry`.
- **Profile.** The data of one ACP agent in `adapters/acp_profiles`: its program, environment, modes, permission files and terminal command. The one `acp` adapter runs every ACP agent with its profile.
- **Capability.** A flag in `agent.identified` and in the heartbeat's `agents` that says what a session of an agent can do (`live_mode`, `live_model`, `live_effort`, `questions`, `plan_mode`, `resume`, `fork`, `fork_at`, `chosen_session_id`, `gates_commands`, `usage_windows`, `slash_commands`, `continue_on_mac`). The fronts read the flag, never the agent's name.
- **Chat item.** One entry of the panel's chat in the one format every agent shares (`user`, `message`, `thinking`, `tool`, `plan`, `todo`, `subagent`, `notice`), made on the Mac and sent over the agent socket to the one viewer, never stored: [Chat items](reference/chat-items.md).
- **Front.** The panel or the telegram service: a server app with its own token to core.
- **Spool.** The agent's append-only files of hook records and `agent.*` events, waiting for the forwarder.
- **Outbox.** Core's `notifications` table, read by two independent consumers: Telegram deliveries and web push.
- **Topic.** A session's own Telegram forum topic in the bot's private chat. Not a thread.
- **Thread.** The rows of one multi-step action, shown as one Telegram message edited in place.
- **Alive file.** `agent.alive` in the agent's state folder, touched only while every daemon thread makes progress.
- **Crash-loop fuse.** `agent.crashloop`: set after 5 agent starts in 10 minutes. While it is set, a starting agent exits 0 at once, so launchd stops restarting it. An owner start (panel, Telegram, the Mac app or `mooring ctl start`) clears it.
- **Launcher.** `agent-launcher` inside Mooring.app, the signed program the LaunchAgents start the agent and watchdog through.
