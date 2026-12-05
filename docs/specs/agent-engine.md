# Agent engine: the agent contract

How Tether drives Claude Code, Codex and ACP agents (Hermes, agy, OpenCode) through one contract, so that a new agent is an adapter and a profile, not a new set of hooks, key maps and screen readers. Part of [#86](https://github.com/v-murygin/tether/issues/86); this is [#88](https://github.com/v-murygin/tether/issues/88). The facts it rests on are in [agent-engine-findings.md](agent-engine-findings.md).

Tether has no sessions, settings or habits anyone depends on yet. The design takes the right shape at once: no second path kept for the old way, no old name or value still accepted, no switch between an old and a new engine.

## Two kinds of session

| Kind | Started by | Tether's role | Agents |
|---|---|---|---|
| `platform` | the panel, Telegram, a schedule | runs it: starts, prompts, answers, interrupts, stops | Claude, Codex, ACP agents |
| `external` | the owner, by hand: a terminal, Claude Code Desktop, an IDE | watches it: state, chat, notices | Claude (hooks) |

- A `platform` session runs headless and speaks its agent's protocol. It has no terminal of its own; the machine shell ([#89](https://github.com/v-murygin/tether/issues/89)) covers what needs one (`claude /login`, `codex login`, a look around).
- An `external` session is seen through Claude's hooks, read-only, as today. Its needs-input notices still reach Telegram, and they are answered where the session runs.
- A conversation moves between the two kinds in both directions (see Handoff).
- The `local` kind goes: `tether run`, the `claude` alias, the TUI engine and everything only it needs (typing keys into panes, `dialog_keys`, `modeswitch`, the pane stream, the per-session Terminal tab, the launcher that execs `claude`).

## Handoff between the panel and the Mac

A conversation moves between the two kinds in both directions and stays one session in the panel: one row, the same `agent_session_id`, a new generation for each move. Only one process works on a conversation at a time, so a move first ends the side that runs.

**From the Mac to the panel.** A session started by hand shows a *Continue in panel* button.

- Ended: the button resumes the conversation as a `platform` session, as Resume in platform does today.
- Running and idle between turns: the button asks first ("Stops it in your terminal on <Mac>"), then the agent stops the hand-started process (SIGINT, SIGTERM at 5 s, SIGKILL at 15 s, the pid and start time checked so a reused pid is never hit), waits for its end and resumes the conversation headless. A session in a turn offers the button once the turn ends.
- Claude Code Desktop and an IDE run their own `claude`; stopping it leaves that app showing an ended session. The button says which app runs it when the hook reports it.

**From the panel to the Mac.** A `platform` session shows *Continue on the Mac*.

- The agent lets the current turn finish (or interrupts it on request), shuts the session down and ends the generation with the end reason `handed_off`.
- Then the conversation opens where the owner wants it:
  - Tether.app shows a notice on that Mac; a click opens Terminal in the session's folder with the agent's own resume command (`claude --resume <id>`, `codex resume <id>`, an ACP agent's from its profile).
  - `tether continue <session>` in any terminal on that Mac does the same in place.
  - The panel shows the command to copy.
- When that process starts, its hook (Claude) or its first event reports the same `agent_session_id` on the same Mac, and core attaches it to the handed-off row as its next generation, `external`, instead of a new row. Telegram's topic and the panel's history stay one thread.

**Rules.**

- A move to the panel is refused while a turn runs or a dialog is open in the hand-started session, because stopping it then loses that turn's work.
- Only Claude sessions come from the Mac to the panel, because only Claude is watched by hooks. Any agent goes from the panel to the Mac when its CLI resumes by id.
- A conversation started headless by `claude -p` is written with an SDK entrypoint, which Claude's own `--resume` picker may leave out; Tether always resumes by id, so the picker is never needed.

## Parts

```mermaid
flowchart LR
  subgraph mac ["A Mac"]
    subgraph pane ["tmux -L wm, cs-ID"]
      bridge["bridge<br/>owns the agent process"]
      cli["agent CLI<br/>claude -p, codex app-server, hermes acp"]
    end
    daemon["tether agent<br/>adapter per session"]
    spool[("spool")]
    hook["tether hook<br/>external sessions"]
  end
  core["core"]
  panel["panel relay"]

  bridge -- "stdio" --> cli
  daemon -- "unix socket 0600" --> bridge
  daemon -- "contract events" --> spool --> core
  hook --> spool
  daemon -- "chat items" --> panel
  panel -- "prompt, decide, interrupt, mode, model" --> daemon
```

- **Bridge** (`wm_agent.bridge`): the first and only process the pane starts. It reads and deletes the 0600 launch spec, starts the agent CLI as its child with the spec's argv, folder and environment, and serves the child's stdio on a unix socket. It knows no protocol: it moves lines.
- **Adapter** (one per protocol, in the daemon): speaks the agent's protocol over the bridge socket, turns it into contract events and chat items, and turns contract commands into protocol messages. Three adapters: `claude`, `codex`, `acp`.
- **Profile** (data, per ACP agent): program, args, how the model is passed, config folder variables, environment to set and to strip, how slash commands are named.
- **tmux** stays only as the supervisor: a session's processes outlive a restart of the Tether agent, launchd and an update, and the existing snapshot, generation and reconcile logic keeps working. No one types into these panes and no one streams them.

## The bridge

- **Socket.** `<state>/b/<session id>.sock`, folder 0700, socket 0600, one client at a time; a second client is dropped. The agent refuses to start a session whose socket path would pass macOS's 104-byte limit.
- **Sequence numbers.** Every line the child writes gets the next number of its generation. The bridge keeps the lines the client has not acknowledged, up to 8 MiB; the client acknowledges a number once the event it made is in the spool. On connect the bridge replays every unacknowledged line in order. On overflow it keeps the newest lines and sends a gap marker; the adapter then rereads the state from the agent where the protocol allows, otherwise the session reads `unknown` until its next event.
- **Identity.** The pane pid is the bridge's pid. The bridge reports the child's pid and exit status on the socket and exits with the child's status, so the heartbeat snapshot and `end_session` keep working.
- **Restart of the Tether agent.** The bridge and the agent CLI keep running; the daemon reconnects to every live session's socket on start and resumes from the replay. A reboot ends sessions (`rebooted`).
- **Stop.** The adapter sends the protocol's own shutdown (closing stdin for Claude and Codex, `session/cancel` then close for ACP); the bridge sends SIGTERM to the child at 5 s and SIGKILL at 15 s.

## Commands to an adapter

| Command | Claude | Codex | ACP |
|---|---|---|---|
| `prompt(text, attachments)` | `user` message | `turn/start`, or `turn/steer` while a turn runs | `session/prompt` |
| `interrupt` | `interrupt` control request | `turn/interrupt` | `session/cancel` |
| `decide(request_id, decision)` | `can_use_tool` response: allow, allow with `updatedInput`, deny with a message | `{"decision": ...}` response | `{"outcome": {"outcome": "selected", "optionId": ...}}` |
| `answer(request_id, answers)` | allow with `updatedInput.answers` | `item/tool/requestUserInput` response | not offered |
| `set_mode(mode)` | `set_permission_mode` | carried by the next `turn/start` | `session/set_config_option` (mode) |
| `set_model(model, effort)` | `set_model`; effort restarts the session | carried by the next `turn/start` | `session/set_config_option` (model, reasoning effort) |
| `shutdown` | close stdin | close stdin | `session/cancel`, close |

Owner text is one JSON string inside the protocol. It never reaches a shell or a tmux argument. A lone slash command is sent as a prompt; the agent runs it (the findings list which ones answer in text).

## Events from an adapter

Two streams leave an adapter, and they never mix.

**To core, through the spool.** The spool, forwarder, batching, offsets and `event_id` dedupe that hook records use, with types in the `agent.` namespace and only allowlisted fields. `event_id` is `<session>-<generation>-<bridge sequence>`, so a replay after a restart is deduplicated by core.

| Type | Fields | Core's effect |
|---|---|---|
| `agent.identified` | `agent`, `agent_session_id`, `model`, `effort`, `mode`, `capabilities`, `agent_version` | Stores them on the session; `idle`, or `running` when a prompt was given |
| `agent.turn_started` | `turn_id` | `running`; open markers and the last error are cleared |
| `agent.approval` | `request_id`, `kind` (`tool`, `edit`, `command`, `plan`, `form`), `tool_name`, `call_key`, `options` (label and decision each) | `needs_input` (`permission`), a marker keyed by `request_id` |
| `agent.question` | `request_id`, `questions` (question, header, option labels, multi) | `needs_input` (`question`), a marker with the questions |
| `agent.resolved` | `request_id`, `decision` | Closes that marker; `running` |
| `agent.turn_ended` | `turn_id`, `status` (`completed`, `interrupted`, `failed`), `error_class` (`limit`, `auth`, `transient`, `fatal`), `resets_at` | `idle`; `failed` writes the failed notice, `limit` the silent paused notice |
| `agent.mode` | `mode` | Stores the acknowledged mode |
| `agent.model` | `model`, `effort` | Stores them |
| `agent.usage` | `account`, `windows` (kind, used percent, resets at) | Updates that account's usage on the machine |
| `agent.exited` | `status` | Ends the session (`exited` or `crashed`) |

Order rules every adapter keeps, so core's state machine can trust them:

- One turn at a time: `agent.turn_started` comes before any approval or question of that turn, and `agent.turn_ended` after them.
- A turn's end closes every marker it opened, so a late button never answers a dead request.
- `agent.exited` is last; nothing follows it in that generation.
- A `request_id` is never reused in a session.

Hook records of `external` sessions keep their own types and rules in core; they are the only hook records left.

**To the panel, live: chat items.** See Chat.

## Answers

1. A front posts the answer to `POST /api/sessions/<id>/answers`; core consumes the marker once and returns `{request_id, decision}` or `{request_id, answers}`.
2. The front sends a `decide` frame `{session, request_id, decision | answers, ack}` to the agent (the bot through the panel's internal route); the adapter writes the protocol's answer and acks.
3. The agent's `agent.resolved` event closes the marker for good. A `decide` for a request the adapter no longer holds is acked `stale`.

The agent socket's frames for a session are `prompt`, `decide`, `interrupt`, `mode`, `model`, `chat-attach` and `chat-detach`. There is no `keys` frame and no dialog guard: the protocol keeps prompts and answers apart, so text can no longer confirm a dialog by accident.

## Capabilities

`agent.identified` carries what the session can do, and the fronts read these flags instead of the agent's name:

| Flag | Claude | Codex | Hermes |
|---|---|---|---|
| `live_mode` | yes | yes | yes |
| `live_model` | yes | yes | yes |
| `live_effort` | no (restart) | yes | yes |
| `questions` | yes | yes | no |
| `plan_mode` | yes | no | no |
| `resume` | yes | yes | yes |
| `fork` | yes | yes | yes |
| `fork_at` | yes | not yet | no |
| `chosen_session_id` | yes | no | no |
| `gates_commands` | yes | yes | no |
| `usage_windows` | yes | yes | no |
| `slash_commands` | yes | no | yes |

`gates_commands: no` means the agent runs shell commands without asking in every mode; the panel says so on the session and in New session.

## Modes

Tether has its own mode names, and each adapter maps them to its agent's. The panel, the bot, schedules, `forbidden_modes`, core's validation and the stored sessions use only these names. A mode an agent cannot keep is not offered for it.

| Mode | Means | Claude (`--permission-mode`) | Codex (approval policy, sandbox) | Hermes (`edit_approval_policy`) |
|---|---|---|---|---|
| `ask` | Asks before every edit and command the rules do not allow | `manual` | `untrusted`, `workspace-write` | `ask` |
| `auto_edit` | Edits in the folder without asking, asks for the rest | `acceptEdits` | `on-request`, `workspace-write` | `workspace_session` |
| `plan` | Reads and plans, changes nothing until the plan is approved | `plan` | not offered | not offered |
| `auto` | The agent's own judge decides what to ask | `auto` | not offered | not offered |
| `allowed_only` | Runs only what the rules allow, refuses the rest without asking | `dontAsk` | `never`, `read-only` | not offered |
| `full` | Asks nothing | `bypassPermissions` with `--allow-dangerously-skip-permissions` | `never`, `danger-full-access` | `session` |

- The adapter maps back too: Claude's `status` and `init` messages report its own name (`default` for `manual`), and `agent.identified` and `agent.mode` carry Tether's.
- `forbidden_modes` in the Mac's config takes these names. The agent checks them at start and on every `set_mode`, for every agent.
- The default for a new session is `auto` for Claude and `ask` for the others.

## Models

- The agent asks each installed agent for its models once at start and after an update: Claude's `initialize` (`models`, with the effort levels each supports), Codex's `model/list` (with `supportedReasoningEfforts` and the default), an ACP agent's model config option. It sends them with the heartbeat as `agents`: per agent its version, whether it is signed in, its models and its default.
- New session, Resume, Fork and schedules offer that list for the chosen agent and Mac. No front keeps its own list of models or efforts.
- Codex takes the model of `~/.codex/config.toml` when none is given, also for a fork; the adapter always sends the session's model.

## Accounts

- An account belongs to an agent. The heartbeat's `accounts` carries `{agent, id, label, active, usage}` per account.
- **Claude.** cswap is the source of the list. A start that names an account runs `cswap run <n> -- claude -p ...`, so two sessions run on two accounts and the Mac's active account does not move. Switching the Mac's active account (`switch_account`) stays for sessions started without one and for `external` work.
- **Codex.** One `CODEX_HOME` per account; the adapter reads `account/read` and `account/rateLimits/read` ([#92](https://github.com/v-murygin/tether/issues/92)).
- **Usage.** `agent.usage` from a live session and the heartbeat's reading meet in core per account.
- **Environment.** Each profile names the variables to strip. Claude's adapter strips `ANTHROPIC_API_KEY` unless the Mac's config asks for the API, because in `-p` mode the key wins over the subscription and bills the API.

## Chat

One chat format for every agent and every kind of session, made on the Mac; the panel renders only this format.

- **Items.** `{id, turn, kind, ...}` with `kind` one of `user`, `message`, `thinking`, `tool`, `plan`, `todo`, `subagent`, `notice`. A `tool` item has a `tool_kind` (`read`, `edit`, `command`, `search`, `fetch`, `mcp`, `other`), a title, its input as the agent gave it, its output, a status and, while it waits, the `request_id` of its approval. Items stream as `started`, `delta` and `completed`.
- **Live.** The adapter makes items from the protocol stream: Claude's stream-json messages, Codex's `item/*` notifications, ACP's `session/update`.
- **History.** The agent reads past items from where the agent keeps them and makes the same items: Claude's transcript file (for `platform` and `external` sessions alike), Codex's `thread/read` and `thread/turns/list`, ACP's `session/load` replay. History is read live and never stored.
- **Transport.** `chat` frames over the agent socket, as today: never stored, never logged, never sent to core or Telegram. An approval card in the panel shows the request's details (the command, the diff) from the `tool` item that carries its `request_id`.

The panel's Claude transcript schemas and parsers move to the agent, which is the one place that knows each agent's format.

## Data

The names say what a field is for every agent; nothing in the schema, the API, the spool, the socket or the fronts is named after Claude except what is Claude's own (`cswap_version`). Core applies `db/schema.sql` on every start, so the changes are guarded and idempotent. Agreed for [#90](https://github.com/v-murygin/tether/issues/90):

```sql
DO $$ BEGIN
  IF EXISTS (SELECT 1 FROM information_schema.columns
             WHERE table_name = 'sessions' AND column_name = 'claude_session_id') THEN
    ALTER TABLE sessions RENAME COLUMN claude_session_id TO agent_session_id;
    ALTER TABLE sessions RENAME COLUMN claude_pid TO agent_pid;
    ALTER TABLE sessions RENAME COLUMN claude_pid_start TO agent_pid_start;
  END IF;
  UPDATE sessions SET origin = 'external' WHERE origin = 'local';
  ALTER TABLE sessions DROP CONSTRAINT IF EXISTS sessions_origin_check;
  ALTER TABLE sessions ADD CONSTRAINT sessions_origin_check
    CHECK (origin IN ('platform','external'));
END $$;
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS agent text NOT NULL DEFAULT 'claude';
ALTER TABLE sessions ADD COLUMN IF NOT EXISTS capabilities jsonb;
ALTER TABLE schedules ADD COLUMN IF NOT EXISTS agent text NOT NULL DEFAULT 'claude';
UPDATE sessions SET permission_mode = CASE permission_mode
  WHEN 'manual' THEN 'ask' WHEN 'acceptEdits' THEN 'auto_edit'
  WHEN 'dontAsk' THEN 'allowed_only' WHEN 'bypassPermissions' THEN 'full'
  ELSE permission_mode END;
UPDATE schedules SET permission_mode = CASE permission_mode
  WHEN 'manual' THEN 'ask' WHEN 'acceptEdits' THEN 'auto_edit'
  WHEN 'dontAsk' THEN 'allowed_only' WHEN 'bypassPermissions' THEN 'full'
  ELSE permission_mode END;
```

- The deployed `CREATE TABLE` bodies stay as they are, so a new database is made with the old names and changed by the same statements on its first start. Postgres carries the unique index on external sessions (`uq_sessions_external_pid`) over to the renamed columns.
- `agent_pid` is the pid of the agent process: the bridge's child for a `platform` session, the hooked process for an `external` one.
- The renames run through the code, the API bodies, the spool record, the agent socket frames, the panel's and the bot's types and the Mac app's contract files in the same change. The hook reads Claude's own payload names and writes the neutral ones.
- A marker gains `request_id` inside the existing `markers` JSON; no column.
- `start` and `resume` commands carry `agent`; an agent that does not know the field refuses the command, so a Mac on an old agent fails loud instead of starting the wrong thing. Core refuses a start for an agent kind the Mac does not report in `agents`.

## Security

- Core receives only allowlisted fields, as from the hook: names, ids, labels, hashes, states. Never a prompt, a message, a command line, a diff or a tool's output.
- Chat items follow the chat rules: over the agent socket only, never logged, never stored.
- The bridge socket is 0600 in a 0700 folder of the agent's state, and serves one client.
- Owner text is a JSON field inside the protocol; nothing is interpolated into a shell.
- Every profile strips the login variables of other accounts and providers, so a signed-out agent never falls back to a key it should not use.

## Tests

- **Fakes.** One fake per protocol in `agent/tests`: a Claude stream-json fake, a Codex app-server fake and an ACP fake, each driven by a script of what to send and what to expect. No test runs a real `claude`, `codex`, `hermes`, `agy` or `opencode`.
- **Fixtures.** Recorded sessions of each real CLI at its pinned version, redacted (ids, paths, accounts, keys), replayed against the adapter. A new CLI version is recorded again, so a changed protocol breaks the adapter's tests, not a session. A small recorder (`tether dev record`) writes them.
- **Codex schema.** The JSON schema of the pinned `codex app-server` is kept beside its fixtures, with its version, and the fixtures are checked against it.
- **Bridge.** Real tmux on a private `wm-test-*` socket with a fake child: replay after a client disconnect, the acknowledgement window, overflow and the gap marker, exit status, stop.
- **Core.** The `agent.*` rules of the state machine against the order rules above, with the Postgres test database.

## Taken from herder and happy

Both are open source under permissive licenses ([herder](https://github.com/herder-sh/herder): Apache-2.0, [happy](https://github.com/slopus/happy): MIT). What is ported is ported into Python with its source, commit and license in `agent/THIRD_PARTY.md`, as `claude_paths.py` already is.

| Take | From | For |
|---|---|---|
| The adapter shape: commands, events, capabilities and the order rules | herder `crates/herder-adapters/src/lib.rs` | the contract above |
| Claude's control protocol: initialize, `can_use_tool`, questions, cancelled requests, safety checks in bypass mode | herder `crates/herder-adapters/src/claude/mod.rs` | the Claude adapter |
| Codex app-server client: approvals keyed by thread and item, a second approval for one item, the abort race, reconnect and resume | happy `packages/happy-cli/src/codex/codexAppServerClient.ts`, herder `crates/herder-adapters/src/codex/session.rs` | the Codex adapter |
| Codex modes as approval policy and sandbox pairs | happy `packages/happy-cli/src/codex/executionPolicy.ts` | the mode table |
| Codex items into chat items | happy `packages/happy-cli/src/codex/utils/sessionProtocolMapper.ts` | Chat |
| The generic ACP adapter and data-only profiles (program, args, config folder variables, environment to set and strip) | herder `crates/herder-adapters/src/acp/session.rs` and `acp/profile.rs` | the ACP adapter |
| ACP updates into items, and idle without a turn end | happy `packages/happy-cli/src/agent/acp/sessionUpdateHandlers.ts`, `AcpBackend.ts` | the ACP adapter |
| Error classes by phrase: limit, auth, transient, fatal | herder `crates/herder-adapters/src/acp/classify.rs` | `error_class` |
| Recording and replaying protocol sessions, with a redactor for tokens, keys and emails | herder `crates/herder-adapters/src/record.rs` and `fixture.rs` | Tests |

## Order of work

| Step | Issue | Lands |
|---|---|---|
| Machine shell | [#89](https://github.com/v-murygin/tether/issues/89) | any time |
| Claude, first slice | [#90](https://github.com/v-murygin/tether/issues/90) | the data changes and renames, the mode names, the bridge, the Claude adapter, `agent.*` in core, `prompt`, `decide`, `interrupt`, chat items for Claude live and from transcripts, models from the agent; `platform` sessions run headless from here on |
| Claude, parity | [#91](https://github.com/v-murygin/tether/issues/91) | questions, plan mode, live mode and model, resume, fork and fork at a message, usage and accounts, Telegram |
| Handoff | [#96](https://github.com/v-murygin/tether/issues/96) | Continue in panel, Continue on the Mac, `tether continue`, the Tether.app notice, attaching a run to its row |
| Codex | [#92](https://github.com/v-murygin/tether/issues/92) | the Codex adapter, Codex accounts, the agent picker |
| ACP | [#93](https://github.com/v-murygin/tether/issues/93) | the ACP adapter and profiles |
| Mac app | [#94](https://github.com/v-murygin/tether/issues/94) | tools and doctor per agent |
| Clean-up | [#95](https://github.com/v-murygin/tether/issues/95) | the `local` kind, `tether run`, the alias, keys into panes, `dialog_keys`, `modeswitch`, the pane stream and the Terminal tab removed; these specs folded into the regular docs |

Between [#90](https://github.com/v-murygin/tether/issues/90) and [#91](https://github.com/v-murygin/tether/issues/91) a `platform` Claude session lacks what [#91](https://github.com/v-murygin/tether/issues/91) adds; nobody depends on it yet, so no old path is kept to cover the gap.

[#79](https://github.com/v-murygin/tether/issues/79) (the agent in Swift) comes after [#91](https://github.com/v-murygin/tether/issues/91): it ports a settled design instead of chasing a moving one. The bridge is small and protocol-free, so it can be the first part ported.

## Open questions

- Does `claude -p` stream-json take a prompt while a turn runs (queued, or refused)? Codex has `turn/steer`.
- Can Claude fork at a message natively (the Agent SDK's `resumeSessionAt`)? If so, the agent's transcript cut goes.
- The events of a hit usage limit, in Claude (`rate_limit_event` with a status other than `allowed`) and Codex.
- Hermes runs shell commands without asking: offer it only with a warning, or only in `full`?
