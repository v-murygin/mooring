# Agents

What Codex and the ACP agents (Hermes, agy and OpenCode) send and accept when they run headless under Mooring, the version each fact was recorded at, and how to record a new version. Claude Code's facts are in [Claude Code facts](claude-code.md); the events and frames every agent shares are in the [protocol](protocol.md), and the flags each agent has are in [its capability table](protocol.md#capabilities).

These CLIs change between releases. Each section names the version its facts come from, and the tests replay the recordings of that version, so a release that changes a fact fails a test before it reaches a session.

| Agent | Command a session runs | Recorded at | Recordings |
|---|---|---|---|
| Codex | `codex app-server` | 0.151.0 | `agent/tests/fixtures/codex/0.151.0/` and the schema of that version |
| Hermes | `hermes acp` | 0.23.4 | `agent/tests/fixtures/acp/hermes/0.23.4/`, written by hand |
| agy | `agy acp` | 1.5.25 | `agent/tests/fixtures/acp/agy/1.5.25/` |
| OpenCode | `opencode acp` | 2.4.5 | `agent/tests/fixtures/acp/opencode/2.4.5/` |

Every agent's session runs in a pane behind [the bridge](protocol.md#the-bridge-socket), which owns the process and moves its lines; the agent's own hooks and plugins still run in headless mode (Codex reports its hooks as `hook/started` and `hook/completed`, which Mooring ignores). Every launch sets `WM_BRIDGED=1` and removes the API keys of the providers Mooring's other agents use, so a signed-out agent never bills an API key: Codex's launch removes `OPENAI_API_KEY`, `CODEX_API_KEY` and `ANTHROPIC_API_KEY`, an ACP agent's `ANTHROPIC_API_KEY`, `OPENAI_API_KEY`, `CODEX_API_KEY` and `CODEX_HOME`.

## Codex

**Command.** `codex app-server`, JSON-RPC over stdio, one object per line without the `jsonrpc` field, one process per session, in the `CODEX_HOME` folder of the session's account (the first of the Mac's [`codex_homes`](configuration.md) for a session without one). A Codex account is that folder; Mooring never reads a Codex auth file and asks the app-server instead.

**Methods Mooring uses.**

| Method | Used for |
|---|---|
| `initialize` with `clientInfo` and `capabilities.experimentalApi: true`, then `initialized` | The handshake of a session and of a thread list or read (the model and account one-shots send `clientInfo` only); the experimental API holds `turn/steer`, `collaborationMode` and `item/tool/requestUserInput` |
| `account/rateLimits/read` | Asked once after the handshake, for `agent.usage` |
| `thread/start`, `thread/resume`, `thread/fork` | Opening the session, with `cwd`, `model`, `approvalPolicy` and `sandbox`, and `threadId` of the source for a resume or a fork; the answer's `thread.id` is the session's conversation id |
| `turn/start` | A prompt between turns: `threadId`, `input: [{"type": "text", "text": ...}]`, `model`, `effort`, `collaborationMode`, and `approvalPolicy` and `sandboxPolicy` only when the mode changed them |
| `turn/steer` | A prompt during a turn: `threadId`, `input` and `expectedTurnId` |
| `turn/interrupt` | `threadId` and `turnId`; answers `{}` and the turn ends `interrupted` |
| `thread/read` with turns | The replay of a running session's chat |
| `thread/list`, `model/list`, `account/read` | A one-shot app-server reads them: the machine's history list, the model catalog, and each account |

Out come `turn/started`, `item/started` and `item/completed` (types `userMessage`, `reasoning`, `agentMessage`, `commandExecution`, `fileChange`, `plan`), deltas, `account/rateLimits/updated`, `thread/status/changed` (`active` with `activeFlags` such as `waitingOnApproval` and `waitingOnUserInput`, `idle`, `systemError`), `serverRequest/resolved` and `turn/completed` with `status` `completed`, `failed` or `interrupted`. The adapter makes events from `turn/started`, `turn/completed`, the server requests, `serverRequest/resolved` for a request still held (`agent.resolved` with `cancelled`) and the rate limits, and chat items from the items; a status change is not an event.

**Approvals.** A command raises the server request `item/commandExecution/requestApproval` (`kind` `command`, `itemId`, `command`, `cwd`, `commandActions`, `proposedExecpolicyAmendment`, `availableDecisions`), a file change `item/fileChange/requestApproval` (`itemId`, `reason`, `grantRoot`). Both are answered with `{"decision": ...}`: `allow` is `accept`, `allow_always` is `acceptForSession` (Codex runs the same command again without asking until the session ends), and `deny` is `decline`; an exec-policy amendment, which Codex keeps past the session, and `cancel` are never sent. `serverRequest/resolved` follows the answer, and a decline reaches the model, which reports the command as rejected.

- The offered decisions follow the request's `availableDecisions`: `allow` when it lists `accept`, `allow_always` when it lists `accept` or `acceptForSession`, and `deny` always, since Codex takes `acceptForSession` and `decline` unlisted too. A request without the list, such as a file change, offers all three. A command request recorded at 0.151.0 lists `accept`, an exec-policy amendment and `cancel`, so it offers `allow`, `allow_always` (`acceptForSession`) and `deny`. A `decide` with a decision the request does not offer is acked `bad_decision`.
- `item/permissions/requestApproval` and `mcpServer/elicitation/request` are declined and leave a notice ("Codex asked for more access; Mooring declined it"); any other request of Codex's gets a JSON-RPC error, so Codex never waits.
- The request id core sees is `<turn id>/<item id>/<n>`, `n` counting the requests of one item from 1, since Codex's own JSON-RPC ids start again in a resumed process.

**Questions.** `item/tool/requestUserInput` carries `threadId`, `turnId`, `itemId`, `isBlocking` and `questions: [{id, header, question, isOther, isSecret, options: [{label, description}]}]`; the answer is `{"answers": {"<question id>": {"answers": ["<text>"]}}}`. Codex raises it only in its `plan` collaboration mode; in any other mode the model answers that it has no such tool. Mooring maps an answer back to Codex's question ids by the question text, so a text repeated within one request is dropped.

**Modes.** A Mooring mode is an approval policy and a sandbox, and `plan` also runs Codex's `plan` collaboration mode.

| Mooring mode | Approval policy | Sandbox |
|---|---|---|
| `ask` | `untrusted` | `workspace-write` |
| `auto_edit` | `on-request` | `workspace-write` |
| `plan` | `on-request` | `read-only`, in the `plan` collaboration mode |
| `allowed_only` | `never` | `read-only` |
| `full` | `never` | `danger-full-access` |

Codex has no `auto` mode. Every `turn/start` carries `collaborationMode`: `plan` in Mooring's `plan` mode and `default` in any other, so leaving plan mode leaves Codex's; its settings hold the model and the effort, since it takes precedence over both, and null developer instructions. A mode change is stored and carried by the next `turn/start`, and acked with `next_turn: true` while a turn runs.

**Models and effort.** `model/list` gives the models the account may use, with `supportedReasoningEfforts` and `isDefault`; the catalog leaves out hidden models and takes the default one as `default_model`. A thread takes the model of `~/.codex/config.toml` unless the client passes one, also a forked thread, so Mooring always sends the session's model. A model change and an effort change are both live: `set_model` with an effort sets both, another model without one takes that model's default, the same model without one keeps its effort. The change rides the next `turn/start`.

**Steer.** A prompt during a turn is `turn/steer` into it, answered `{turnId}`, and acked `steered: true`; a steer opens no turn. A turn that cannot take a steer, or none running, refuses it (a steer sent after the turn ended recorded `-32600`, "no active turn to steer"); the same text then runs as the next `turn/start` and the ack says `steered: false`.

**Resume and fork.** Codex picks the thread id, so a start carries none (`chosen_session_id` is false). `thread/resume` keeps the conversation and the thread id; `thread/fork` gives a new thread id with the whole conversation, and `fork_at` is not offered. `mooring continue` reopens a thread with `codex resume <thread id>` in the account's `CODEX_HOME`.

**Usage.** `account/rateLimits/read` and `account/rateLimits/updated` carry windows `{usedPercent, windowDurationMins, resetsAt}`: a window of 300 minutes is `five_hour`, one of 10080 `seven_day`. An update names only what changed, so each slot merges into the last snapshot; `agent.usage` goes out only when a window changed. The snapshot also holds `credits`, `planType`, `limitId`, `individualLimit` and `rateLimitReachedType`, which Mooring does not read.

**A failed turn.** `turn/completed` has `status: failed`, with `turn.error` and an `error` notification (which adds `willRetry`) carrying `{message, codexErrorInfo, additionalDetails}`. The adapter classifies it from `codexErrorInfo`: `usageLimitExceeded` is `limit` (with the reached window's reset), `unauthorized` or an HTTP 401 is `auth`, `rateLimitExceeded`, `serverOverloaded`, `internalServerError` and the four connection objects (`httpConnectionFailed`, `responseStreamConnectionFailed`, `responseStreamDisconnected`, `responseTooManyFailedAttempts`) are `transient`; any other value falls to the message's wording, and anything that matches nothing is `fatal`. A model the account may not use fails the turn with `codexErrorInfo: "other"` (HTTP 400, "not supported when using Codex with a ChatGPT account") and `thread/status/changed` `systemError`, which is `fatal`.

**Pitfalls.**

- The protocol is marked experimental. Pin the version, and keep the schema of the pinned version: `agent/tests/fixtures/codex/<version>/schema/codex_app_server_protocol.schemas.json`, generated with `codex app-server generate-json-schema --experimental --out <dir>`.
- A forked thread does not inherit the parent's model; the adapter's always-sent model covers it.
- MCP servers that fail to start write errors to stderr and report `mcpServer/startupStatus/updated` with `failed`; the session still works.
- `turn/steer` takes `expectedTurnId` and fails when it is not the active turn; a review or a manual compact turn cannot be steered (`codexErrorInfo` `activeTurnNotSteerable`).

## ACP agents

Hermes, agy and OpenCode speak the Agent Client Protocol: JSON-RPC 2.0 over stdio, one `<program> acp` per session, one adapter for all three, and what differs is each agent's profile (`agent/wm_agent/adapters/acp_profiles.py`): its program and arguments, its minimum version, the config option value each Mooring mode sets, whether it asks before a shell command, whether it lists slash commands, its sign-in command and the command that reopens a session by id. The [ACP schema](https://agentclientprotocol.com/protocol/schema) is the reference for the messages. An agent the owner adds (`custom_agents`) runs through the same adapter with a profile made from its entry and has no recordings; what it offers is in [Sessions](../sessions.md#agents-turned-off-and-agents-you-add).

| Agent | Minimum version | Signs in with | Reopens a session with |
|---|---|---|---|
| Hermes | 0.23.4 | `hermes model` | `hermes --resume <id>` |
| agy | 1.5.0 | `agy acp --login` | `agy --conversation <id>` |
| OpenCode | none | `opencode auth login` | `opencode --session <id>` |

An agent older than its minimum version is not started and reports `signed_in: false` with `below_min`; the fronts say to update it. Each agent keeps its own provider login in its own config, so Mooring's heartbeat carries no accounts for it, and a sign-in is a command the owner runs in the machine shell.

**What Mooring sends.**

| Method | Used for |
|---|---|
| `initialize` | `protocolVersion: 1`, `clientCapabilities {fs: {readTextFile: false, writeTextFile: false}, terminal: false}` and `clientInfo`; an `fs/*` or `terminal/*` request of the agent gets a JSON-RPC error, so the agent uses its own tools and Mooring is no file system and no terminal |
| `session/new`, `session/load`, `session/resume`, `session/fork` | Opening the session with `cwd`, no MCP servers and, for the last three, the source's `sessionId`; a resume uses `session/load` when `loadSession` is offered, else `session/resume`; an agent that offers neither (or no fork for a fork) is refused |
| `session/set_config_option` | The session's mode, model and effort, after the session opens and on a live change |
| `session/prompt` | A turn; its answer ends it |
| `session/cancel` | An interrupt; every open permission request is then answered `cancelled`, and the prompt's answer (`stopReason: "cancelled"`) comes last |

`agent.identified` follows the answers to the session request and to the mode, model and effort the agent runs another value of, with the session id the agent picked (`chosen_session_id` is false); a prompt before it is `busy`, so none runs in the agent's own default mode.

**Updates Mooring reads.** `agent_message_chunk`, `agent_thought_chunk`, `tool_call`, `tool_call_update` and `plan` become chat items. `session_info_update` gives the title, `usage_update` the context size (`used` becomes the `context_tokens` fact; ACP gives no usage windows), `config_option_update` and `current_mode_update` the live mode and model, and `available_commands_update` the agent's slash commands. The `session/prompt` answer ends the turn: `end_turn` is `completed`, `cancelled` is `interrupted`, any other reason `failed` and `fatal`, and an error answer `failed` with a class read from its message (`limit`, `auth`, `transient` or `fatal`; no reset time).

**Approvals.** `session/request_permission` becomes `agent.approval`: `kind` `edit` for an `edit` tool call, `command` for `execute`, else `tool`; the options Mooring takes are the first of each kind offered, `allow_once` for `allow`, `allow_always` for `allow_always` and `reject_once` (else `reject_always`) for `deny`, and the answer is `{"outcome": {"outcome": "selected", "optionId": <id>}}`. The request id is `<toolCallId>/<JSON-RPC id of the request>`. ACP has no question request (`questions` is false) and no steer: one prompt during a turn is held (`queued`) and another is `busy`. A permission request that arrives after an interrupt is answered `{"outcome": {"outcome": "cancelled"}}` at once.

**Modes, models and effort.** The session's config options give them: the option of category `mode` (or the agent's `modes`), the one of category `model`, and the one of category `thought_level`, whose values are the efforts of every model. The probe reads them without a prompt. A Mooring mode is a mode option value set with `session/set_config_option` after the session opens; a mode the profile does not map is not offered, and an agent that maps none is offered `ask` alone.

**History.** A running session's replay is the adapter's own items, which include the replay of the `session/load` the session opened with; a session no process runs is read by a one-shot `<program> acp` with `initialize` and `session/load` in the session's folder. An agent whose `initialize` does not offer `loadSession` keeps no history Mooring can read.

**The probe.** At start and when `<program> --version` changes, a one-shot `<program> acp` in `<state dir>/probe/<agent>/` answers `initialize` and one `session/new`; no prompt is sent and no tokens are spent, but an agent that lists its sessions may list that empty one. `session/new` answered `auth_required` (-32000) is signed out. The agent's [heartbeat entry](protocol.md#heartbeat) is built from the answers.

### Hermes

**Version.** 0.23.4. The facts below come from trying Hermes by hand; no recording of that run exists, so the fixtures are written by hand from the ACP schema and those facts, and each starts with a `# Hand-written` line. A recording replaces each file (see [Recording a new version](#recording-a-new-version)).

**Modes.** One config option, `edit_approval_policy` (category `mode`): `ask`, `workspace_session` and `session` are Mooring's `ask`, `auto_edit` and `full`. Hermes has no plan, auto or allowed-only mode, so the profile maps no more.

**Approvals.** A file edit raises `session/request_permission` with the tool call (kind `edit`, the diff) and the options `allow_once` and `deny`; `{"outcome": {"outcome": "selected", "optionId": "allow_once"}}` applies the edit. A shell command raises no permission request in any mode, because the option is an edit approval policy and ACP does not gate commands: the adapter cannot enforce a mode for them, so `gates_commands` is false, and the fronts say "Hermes runs shell commands without asking, in every mode" wherever the mode is chosen.

**Models and effort.** The model option lists provider-prefixed models, for example `openrouter:openrouter/free`; `session/set_config_option` with `configId: "model"` changes the model of that session only and leaves the default in Hermes's own config. A new `usage_update` then reports the model's context size. The effort is the `reasoning_effort` option.

**Resume and fork.** `initialize` answers `loadSession` and a session `fork`, `list` and `resume`; Mooring resumes with `session/load`.

**Usage.** `usage_update` carries the context size only.

**Pitfalls.**

- A failed turn comes as a message chunk with the provider's reason, and `session/prompt` answers a JSON-RPC error with `data.details: admitted_turn_failed`. Seen at 0.23.4: a configured model the provider does not serve (404), an OpenRouter account whose data policy refuses free models that train on prompts (404 "guardrail restrictions and data policy"), and free models that were rate limited.
- Hermes brings its own memory and persona into the session; it answered in the language its memory names.
- A hand-written fixture never shows a gated shell command. A profile's `gates_commands` is true only when a recorded `turn-shell` fixture shows a permission request for an `execute` call, which agy's and OpenCode's do and Hermes's does not.

### agy

**Version.** 1.5.25, recorded. The command is `agy acp`, and `agy acp --login` signs in.

**Modes.** One config option, `mode` (category `mode`; `session/new` also answers the older `modes` list, and `session/set_mode` works): `default`, `accept-edits`, `auto` and `plan` are Mooring's `ask`, `auto_edit`, `auto` and `plan`. `auto` approves edits and safe commands and still asks before irreversible actions. agy has no mode that never asks, so it offers no `full`. An unknown mode answers `-32602`.

**Approvals.** In `default` agy asks before a file edit and before a shell command, which makes it the agent whose `gates_commands` is true by a recording. The request's options are `allow` (`allow_once`) and `deny` (`reject_once`), so `allow_always` is never offered. The JSON-RPC id of a request is a string. A denied edit ends the turn `end_turn` with the tool call `failed`; a cancel is `session/cancel`, then the request answered `{"outcome": {"outcome": "cancelled"}}`, then the prompt's answer with `stopReason: "cancelled"`.

**Models and effort.** The `model` option lists the models (`session/new` also lists them as `models.availableModels`, which Mooring does not read); `thought_level` is the effort (`low`, `medium`, `high` and `xhigh` at 1.5.25). Both are live. agy answers `-32602` ("Unknown model ID") to `session/set_config_option` with a model it does not list, and the adapter checks the model against the option's values first and acks `unknown_model`, so a failed turn cannot be provoked that way.

**Resume and fork.** `initialize` answers `loadSession` and the session capabilities `resume`, `close`, `load`, `list`, `additionalDirectories` and `fork`.

**Usage.** `usage_update` carries the context size only; the prompt's answer carries token counts, which Mooring does not read.

**Pitfalls.**

- agy runs a shell command in its own working directory, not the session's `cwd`. The bridge starts it in the session's folder, so the two agree; a recording is made from the throwaway folder itself.
- A single edit may raise the permission request twice in one turn.
- The agent's sign-in offers several methods (a Google account, an enterprise account, an API key, a platform login); `session/new` answers `auth_required` until one is done.

### OpenCode

**Version.** 2.4.5, recorded. The command is `opencode acp`, and `opencode auth login` signs in; `initialize` lists the method `opencode-login`.

**Modes.** The `mode` option (category `mode`) has two values, `build` and `plan`. OpenCode never asks with its default permissions: edits and shell commands run unasked whatever its `mode`. It asks only when its config sets `permission.edit` or `permission.bash` to `ask`, and it reads that config once, at start. So the launch writes the mode's permission file to `<state dir>/opencode/permission-<mode>.json` (owner-only) and names it in `OPENCODE_CONFIG` (the inline `OPENCODE_CONFIG_CONTENT` is not read by 2.4.5):

| Mooring mode | `mode` option | `permission.edit` | `permission.bash` |
|---|---|---|---|
| `ask` | `build` | `ask` | `ask` |
| `auto_edit` | `build` | `allow` | `ask` |
| `plan` | `plan` | `ask` | `ask` |
| `full` | `build` | `allow` | `allow` |

OpenCode has no `auto` or `allowed_only` mode. A running session keeps its mode: `live_mode` is false and a live change is acked `start_only`, nothing written. Several Mooring modes share `build`, so the session keeps its own mode while OpenCode reports `build`.

**Approvals.** With a permission file that asks, a file edit and a shell command both raise `session/request_permission` with the options `once` (`allow_once`), `always` (`allow_always`) and `reject` (`reject_once`), so all three decisions are offered. OpenCode also sends `$/cancel_request` for its own request once it is answered after a cancel, ACP's protocol-level cancel, which the adapter ignores.

**Models and effort.** The `model` option lists `provider/model` values and is live; its default is a free model. The effort option has the category `thought_level` and values that depend on the model (`max` and `default` for the free default model, up to `low`, `medium`, `high`, `xhigh`, `max` and `default` at 2.4.5). No failed turn is recorded for OpenCode, because it serves the model the recording script names; a test that needs one builds the agent's error answer by hand.

**Resume and fork.** `initialize` answers `loadSession` and the session capabilities `additionalDirectories`, `close`, `delete`, `fork`, `list` and `resume`.

**Usage.** `usage_update` carries the context size; the prompt's answer carries token counts, which Mooring does not read.

**Pitfalls.**

- `session/new` answers no `modes` list, only the config options.
- The session list is the agent's, filtered to the throwaway folder in a recording, so no title of a real conversation is kept.

## Recording a new version

A recording is made by hand on a Mac where the CLI is installed and signed in, in a throwaway git repository, with [`mooring dev record`](cli.md#mooring-dev); the tests run only fakes that replay it. The steps, with the commands and each agent's `--set` values in [Recording an agent's protocol](../development.md#recording-an-agents-protocol):

1. Install the new version and read it with `<cli> --version`. Make a throwaway git repository with a file the scripts can edit.
2. For Codex, generate the schema of that version with `codex app-server generate-json-schema --experimental --out <dir>` and keep the one file `codex_app_server_protocol.schemas.json` under `agent/tests/fixtures/codex/<version>/schema/`.
3. Record every script in `agent/tests/fixtures/codex/record/` (or `agent/tests/fixtures/acp/record/<agent>/`) into `agent/tests/fixtures/codex/<version>/` (or `agent/tests/fixtures/acp/<agent>/<version>/`), one `mooring dev record --out <fixture> --script <script> --set ... --agent <name> --cli-version <version> --ignore-key clientInfo -- <command>` each. A script names the fixture it records and the `--set` values it needs in its first lines. For an ACP agent record the turn fixtures before `session-load`, so the throwaway folder holds the sessions it lists, and read the config ids and permission option ids from a first `session/new` answer and a first `session/request_permission`.
4. Read each fixture before committing it. The recorder redacts what it writes (emails, home paths, the login name, the Mac's host name, credentials, account, thread and session ids), and `uv run mooring dev redact <fixture> --redact '<regex>'` redacts again; the tests fail on an email, a home path, a credential, the login name or the host name left in a fixture.
5. Run the agent's tests. The adapters, the profile and the fixtures move together: a changed fact is a changed adapter or profile, a changed minimum version is a changed `min_version`, and this page and the protocol reference change in the same commit. The previous version's folder goes once the adapter runs the new one.
6. For Hermes, a recording replaces each hand-written file; the test that every fixture is a recording is skipped, with the file named, only for a file that still starts with `# Hand-written`.
