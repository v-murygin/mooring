# Claude Code facts

Mooring drives a platform session through Claude Code's stream-json protocol, watches an external session through its hooks, and reads both through their transcript files; none of these is a stable API. This page records what Mooring measured and relies on. Each fact below is observed behaviour of the CLI, and the code that depends on it is named, so a Claude Code upgrade can be checked against this page. Codex's and the ACP agents' facts are in [Agents](agent-clis.md).

Measured on `claude` 2.1.329 to 2.1.337, `tmux` 3.7c, `cswap` 0.29.0, with the platform sessions in panes of a tmux server started by a LaunchAgent. When a new Claude Code release changes one of these facts, change the code and this page together.

## Hooks

Every hook payload carries `session_id`, `cwd`, `transcript_path` and `hook_event_name`. Mooring registers hooks for `SessionStart`, `UserPromptSubmit`, `PermissionRequest`, `PermissionDenied`, `PostToolUse`, `PostToolUseFailure`, `Elicitation`, `ElicitationResult`, `Notification`, `Stop`, `StopFailure` and `SessionEnd`, plus `PreToolUse` for `AskUserQuestion` only. `mooring hook` keeps an allowlist of these fields and drops the rest (see [the spool](protocol.md#the-spool)). The hooks fire in a platform session's `claude -p` too; the hook sees `WM_BRIDGED=1` there and writes nothing, since the protocol already says it.

| Event | Fields Mooring uses or the CLI sends |
|---|---|
| `SessionStart` | `source` (`startup`, `clear`, `resume`, `fork`, `compact`); `model` on `startup` and `compact`; on `resume` and `fork`, in place of `model`, `context_tokens`, `estimated_cache_write_usd`, `prompt_cache_likely_expired` and `seconds_since_last_response`; `clear` has none of these |
| `UserPromptSubmit` | `permission_mode`, `prompt` |
| `PreToolUse` | `tool_name`, `tool_input`, `tool_use_id`, `permission_mode`, `effort {level}`; `mcp_server {name, source}` for MCP tools; `agent_id` and `agent_type` inside a subagent |
| `PermissionRequest` | `tool_name`, `tool_input`, `permission_mode`, `effort`, `permission_suggestions` (absent for `AskUserQuestion` and `ExitPlanMode`); `mcp_server`; `agent_id`, `agent_type`. It has no `tool_use_id` |
| `PermissionDenied` | `tool_name`, `tool_input`, `tool_use_id`, `reason`, `permission_mode`, `effort`. Only an auto-mode classifier denial fires it |
| `PostToolUse` | `tool_name`, `tool_input`, `tool_response`, `tool_use_id`, `duration_ms`, `permission_mode`, `effort`; `mcp_server`; `agent_id`, `agent_type` |
| `PostToolUseFailure` | as `PostToolUse` with `error` and `is_interrupt` instead of `tool_response` |
| `Notification` | `message`, `notification_type` |
| `Stop` | `last_assistant_message`, `stop_hook_active`, `background_tasks`, `session_crons`, `permission_mode`, `effort` |
| `SubagentStart`, `SubagentStop` | `agent_id`, `agent_type`; `SubagentStop` also `agent_transcript_path`, `last_assistant_message`, `background_tasks` |
| `Elicitation` | `mcp_server_name`, `message`, `mode` (`form`), `requested_schema` |
| `ElicitationResult` | `mcp_server_name`, `mode`, `action` (`accept`, `decline`, `cancel`), `content` |
| `SessionEnd` | `reason` (`clear`, `prompt_input_exit`, `other`) |

A tool event matches its request by a hash of the agent id, the tool name and the tool input (`call_key`). Two tools break that rule: the input of a `PostToolUse` for `AskUserQuestion` and `ExitPlanMode` differs from the request's, so their call keys cannot match.

Claude Code sets `CLAUDE_CODE_ENTRYPOINT` in a hook's environment to how it was launched. Its values are those of the `app.entrypoint` attribute in Claude Code's [monitoring documentation](https://code.claude.com/docs/en/monitoring-usage#standard-attributes): `cli`, `sdk-cli`, `sdk-ts`, `sdk-py`, `claude-vscode`, `claude-desktop`, `claude-desktop-3p` (Claude Desktop on a third-party deployment), `claude-in-slack`, and `remote`, `remote_desktop`, `remote_mobile` for cloud sessions. The documentation names no JetBrains value: the JetBrains plugin starts the `claude` command in the IDE's terminal, so such a session reads `cli`. `mooring hook` adds `runs_in` to every `SessionStart` record (`agent/wm_agent/hook.py`): `cli` gives `terminal`, `claude-desktop` and `claude-desktop-3p` give `desktop`, `claude-vscode` gives `ide`, and any other value or none gives null. No other event carries it.

A `background_tasks` entry, on `Stop` and `SubagentStop`, is `{id, type, status, description, agent_type}` where `type` is `subagent` or `workflow`; the list is empty when none runs.

### What fires and what does not

- A dialog answered No, or dismissed with Esc, fires no hook: no `PostToolUse`, no `PermissionDenied`, no `Stop`.
- `PermissionDenied` fires only for an auto-mode classifier denial.
- Some dialogs fire no hook and no `Notification` at all, for example the "Teach auto mode about your environment?" dialog after a turn. A waiting marker cannot see it.
- A confirmation for `/model` fires no hook.

### Notifications

| `notification_type` | Message |
|---|---|
| `permission_prompt` | "Claude needs your permission" (tool dialogs and `AskUserQuestion`), "Claude Code needs your approval for the plan" (`ExitPlanMode`), "A sandboxed command needs network access" |
| `idle_prompt` | "Claude is waiting for your input", 60 seconds after `Stop` |
| `elicitation_dialog` | "Claude Code needs your input" |
| `elicitation_response` | `Elicitation response for server "<name>": <action>` |

`permission_prompt` and `elicitation_dialog` arrive about 6 seconds after the request they announce.

## Headless protocol

A platform session runs `claude -p --input-format stream-json --output-format stream-json --verbose --replay-user-messages --permission-prompt-tool stdio`, one JSON object per line on stdin and stdout (`agent/wm_agent/adapters/claude.py`, the argv in `agent/wm_agent/argv.py`).

- **Initialize.** The client sends a `control_request` `initialize`; the `control_response` carries `claude_code_version`, `commands` (each `name`, `description`, `argumentHint`) and `models` (each `value` such as `opus`, `resolvedModel` such as `claude-opus-5-5`, `displayName`, `supportsEffort`, `supportedEffortLevels`), and Claude writes nothing before it. The answer also holds `agents`, `output_style`, `available_output_styles` and `account` (the signed-in account's email, organization and `subscriptionType`); Mooring reads only the three fields above and, from `account`, whether one is present, which is `signed_in`. The email and the organization never leave the agent (`agent/wm_agent/agents_probe.py`). The answer lists every slash command, skill and plugin command the Mac has (298 on the Mac it was measured on). An adopted session sends a second `initialize` for these; whether a second answer matches the first is not measured. Claude writes its `system` `init` line (`session_id`, `model`, `permissionMode`) once a turn starts; its `model` is the resolved id, so the adapter maps it back to the table's `value` and an alias and its id are one model. A `system` `commands_changed` message carries the new `commands`.
- **Prompts.** A prompt is one `user` line, `{type: "user", message: {role: "user", content: <text>}}`, written exactly as given: newlines, quotes, `$(...)` and a leading `/` reach Claude as text. A `/command` in that text runs as it would typed. A turn ends with one `result` line; its `subtype` is `success`, `error_during_execution` (also after an interrupt) or another error. A `user` line written during a turn with `"priority": "later"` waits until the turn ends and runs as a turn of its own, with its own `result`; the adapter writes every prompt during a turn that way. Not measured yet: whether Claude runs a `later` message written while no turn runs, and what an interrupt does to the prompts queued behind the turn; the adapter sets its queue count back to 0 at an interrupted turn's `result`.
- **Messages on stdout.** Every `assistant` and `user` message Claude writes to its transcript also goes to stdout, with `message.id` on an assistant line, `parent_tool_use_id` naming a subagent's call, and a tool result's structured answer as `tool_use_result`; the adapter turns them into chat items ([Chat items](chat-items.md)). `--replay-user-messages` writes each prompt back as a `user` line with the `uuid` its transcript line carries and `isReplay: true`, so a live prompt item has the transcript's id and its fork point. Expected, not yet measured on a recorded run: the echo comes as a line of the prompt's own turn (the adapter takes an `isReplay` line as a line of the turn that runs, and never as a turn's opener), and a task notification Claude adds itself is echoed without the `origin` (`kind: task-notification`) and `promptSource: system` its transcript line has. Its text still opens with `<task-notification>`, so `forkcut.is_prompt` refuses it as a fork point either way; the redacted fixture `full-session.jsonl` has the transcript's `origin` but not that tag, which is why a stream line built from it looks like a prompt in `test_claude_items.py`.
- **Permissions.** A tool that needs permission arrives as a `control_request` `can_use_tool` with `tool_name`, `input`, `tool_use_id` and, when Claude offers them, `permission_suggestions`. The answer is a `control_response` with `{behavior: "allow", updatedInput}` or `{behavior: "deny", message}`; `allow_always` sends the suggestions back as `updatedPermissions`. `AskUserQuestion` arrives the same way, and its answer is an allow whose `updatedInput` adds `answers`, `{<question>: <label>}`, several labels joined with ", ".
- **Slash commands.** A `/command` typed as a prompt runs and answers as an `assistant` text with a `result` of zero turns; `/context`, `/cost` and `/compact` work. A command that opens a menu in the terminal answers in text instead: `/mcp` gives a server count and points to the terminal, `/model` gives the usage and the model list, and `/config` takes `key=value`. So the composer sends a slash command as an ordinary prompt and lists the names from the `initialize` answer (the [`commands` query](protocol.md#queries)). `/model` and `/effort` are the exceptions: Claude Code would save the choice as the Mac's default, so the adapter refuses them (`model_command`) and the model is changed with `set_model` instead ([Models and effort](#models-and-effort)).
- **Interrupt.** A `control_request` `interrupt` stops the turn; Claude may withdraw an open request with `control_cancel_request`, and the turn ends with a `result`.
- **Live changes.** `{subtype: "set_permission_mode", mode}` answers `{mode}` and Claude writes a `system` `status` message with the new `permissionMode`; Claude writes such a message on its own too, for example `default` after a plan is approved. `{subtype: "set_model", model}` answers `{model: <resolved id>}`; whether Claude also writes a new `init` with no turn running is unverified, so the adapter never opens a turn on an `init`; neither touches `~/.claude/settings.json`. An `error` response refuses the change.
- **Usage.** `{subtype: "get_usage"}` answers `rate_limits.five_hour` and `rate_limits.seven_day`, each `utilization` and `resets_at`; the adapter reads `utilization` as a percent and `resets_at` as an ISO time or Unix seconds, which a recorded answer has yet to confirm. Each turn also writes a `rate_limit_event`: `rate_limit_info.status` (`allowed`, `allowed_warning`, `rejected`), `rateLimitType`, `resetsAt` (Unix seconds, 0 for none, the reset of the window `rateLimitType` names), `unifiedWindows.<kind>.utilization` from 0 to 1, and `errorCode: "credits_required"` for a subscription with no usage left. A failed turn after a `rejected` or `credits_required` event ends as `limit` (`agent/wm_agent/adapters/claude.py`).
- **Unknown requests.** A control request the client does not answer leaves Claude waiting, so the adapter answers every other subtype with an error.
- **Model probe.** The agent learns the models from a `claude -p` with the same stream-json flags and no `--permission-prompt-tool` that gets one `initialize` and then a closed stdin (`agent/wm_agent/agents_probe.py`). The answer's `account` says whether Claude is signed in. Expected, not yet measured on a recorded run: such a process writes no transcript and spends no usage, since no prompt reaches it.
- **Environment.** In `-p` an `ANTHROPIC_API_KEY` overrides the subscription and bills the API, so the agent strips it from the session's environment unless the Mac's `claude_api_key` is on. The session's environment is the agent's tmux server's: a key set after that server started reaches no session until the server restarts.
- **Effort.** Claude reports no effort on the protocol; it is the one the session was started with.

## Permission modes

The CLI accepts `--permission-mode` `acceptEdits`, `auto`, `bypassPermissions`, `manual`, `dontAsk` or `plan`. The payload's `permission_mode` is `default` (for `manual`), `plan`, `acceptEdits`, `auto` or `bypassPermissions`. `bypassPermissions` needs `--allow-dangerously-skip-permissions` as well, and a live `set_permission_mode` to it works only in a session started with that flag. The flag only makes the mode available, so every start passes it unless `full` is in the Mac's `forbidden_modes` (`agent/wm_agent/commands.py`).

Mooring's six modes map one to one onto these: Ask `manual`, Auto edit `acceptEdits`, Plan `plan`, Auto `auto`, Allowed only `dontAsk`, Full access `bypassPermissions` (`agent/wm_agent/argv.py`). Claude reports `manual` back as `default`. A platform session changes mode live with `set_permission_mode` (see [Headless protocol](#headless-protocol)).

## Models and effort

- **Context window.** `/context` reports a 1M-token window for `claude-opus-5-5`, `claude-fable-5-2`, `claude-sonnet-5-5` and `claude-haiku-5-5`; the transcript's model id carries no `[1m]` suffix. The panel's table (`panel/web/src/lib/contextWindow.ts`) treats those four ids and any id ending in `[1m]` as 1,000,000 and any other id as 200,000.
- **Switching.** Typing `/model <alias>` works but asks for confirmation mid-conversation, and it writes `"model"` into the user's `~/.claude/settings.json` as the default for every new session on that Mac, even when the session was started with `--setting-sources project,local`. `/effort` saves a default the same way. Mooring therefore never sends either: it changes the model of a running session with the `set_model` control request, which saves nothing, sets effort at start, resume and fork (an effort change restarts the session with resume), and refuses a prompt that opens with `/model` or `/effort`. Effort is readable without typing: assistant entries carry `effort` and `perTurnEffort`, and hooks carry `effort {level}`.
- **Todos.** Claude Code 5.x models have no todo tool unless `CLAUDE_CODE_ENABLE_TODO_TOOLS=1` is set in the session's environment, which the agent does for every session it starts. The tools are then `TaskCreate` (input `{subject, description, activeForm}`; the result's `task.id` is `"1"`, `"2"`, ... in creation order) and `TaskUpdate` (input `{taskId, status}`; statuses `pending`, `in_progress`, `completed`). Older models use `TodoWrite`. The panel rebuilds the list from whichever the transcript holds, the newest source winning.

## Environment of a child process

Claude Code 2.1.x, its hooks and an IDE's terminal set names in the environment of a process (a Bash tool call, a hook, a shell) that belong to one session: `CLAUDECODE`, `CLAUDE_CODE_ENTRYPOINT`, `CLAUDE_CODE_SESSION_ID`, `CLAUDE_PID`, `CLAUDE_CODE_CHILD_SESSION`, `CLAUDE_CODE_CHILD_NOTES_DIR`, `CLAUDE_CODE_MESSAGING_SOCKET`, `CLAUDE_CODE_MESSAGING_TOKEN`, `CLAUDE_CODE_SESSION_ATTENDED`, `CLAUDE_CODE_EXECPATH`, `CLAUDE_CODE_VERSION`, `CLAUDE_EFFORT`, `CLAUDE_PLUGIN_DATA`, `CLAUDE_PLUGIN_ROOT`, `CLAUDE_PROJECT_DIR`, `CLAUDE_ENV_FILE`, `CLAUDE_CODE_SSE_PORT` and `AI_AGENT` (`claude-code_<version>_agent`). `CLAUDE_PROJECT_DIR`, `CLAUDE_ENV_FILE` and `CLAUDE_PLUGIN_ROOT` are set for hooks, and `CLAUDE_CODE_SSE_PORT` by an IDE's terminal. These are the names Mooring removes, with its own `WM_LAUNCHER_PID`, from the environment a session inherits (see [Sessions](../sessions.md#tmux)); the list is not every name a Claude Code version may set. Mooring sets none of them itself: effort travels as `--effort`.

## Starting, resuming and forking

| Goal | Command | Result |
|---|---|---|
| New session | `claude -p ... --session-id <uuid>` | `SessionStart` `source` `startup` |
| Continue a conversation | `cd <cwd from the transcript> && claude -p ... --resume <id>` | Keeps `<id>`; `source` `resume`. `--resume` must run in the conversation's folder |
| Fork | `claude -p ... --resume <id> --fork-session --session-id <new>` | A new id with the history copied, `source` `fork`. The source file is untouched, so the source may be running |

`--resume <id> --session-id <uuid>` without `--fork-session` exits 1 with "--session-id with --continue or --resume also needs --fork-session". The agent adds `--model`, `--effort`, `--permission-mode` and the folder grant below to each of them (`agent/wm_agent/argv.py`); the prompt or message is the first `user` line.

### Forking from a message

Measured on `claude` 2.1.332 with a three-turn conversation made with `-p`:

- Before each prompt the transcript has a `queue-operation` enqueue and dequeue pair, then the `user` line. Of the lines that conversation held, only `user`, `assistant` and `attachment` lines carried `uuid` and `parentUuid`, and every line carried `sessionId`. Its other line types were `session-owner`, `data-flow-records`, `atis-latch`, `last-prompt`, `api-request-shape`, `api-request-blob`, `api-request`, `cost-state` and `mode`.
- A copy of a transcript cut before the `queue-operation` lines of a later prompt, with `sessionId` rewritten on every line and saved as `<new id>.jsonl` in the folder's project folder, resumes with `claude --resume <new id>`, interactively and with `-p`. The conversation ends with the last kept turn: the later prompts are gone from the screen and from the model's context.
- A resume of such a copy keeps the copy's id: new turns are appended to `<new id>.jsonl`, and no other file is made. The source file is untouched.
- `--resume-session-at <message uuid>` cuts a resumed conversation too, but only with `-p`, so an interactive session cannot use it.

The recorded interactive sessions (2.1.329, `agent/tests/fixtures/claude/transcripts/`) hold more:

- `system` lines (`turn_duration`, `stop_hook_summary`, `compact_boundary`, `local_command`) carry `uuid` and `parentUuid` too.
- `file-history-snapshot` and `file-history-delta` lines carry no `sessionId`. A snapshot's `messageId` is the `uuid` of the prompt it belongs to, and the one of a new prompt (`isSnapshotUpdate: false`) can come lines before that prompt, or after it.
- `user`, `assistant`, `attachment` and `system` lines can carry a top-level `session_id` as well as `sessionId`, both the conversation's id.
- A `/compact` writes a `compact_boundary`, the `isCompactSummary` line and an `isMeta` `<local-command-caveat>` line before the `<command-name>/compact` line; the summary, the caveat and the command line share one `promptId`.

The agent cuts the copy itself (`agent/wm_agent/forkcut.py`) and starts it with `--resume <new id>`, never `--fork-session` (see [Sessions](../sessions.md#resume-fork-archive)). Lines written for the next prompt ahead of it stay out of the copy: its queue pair, its snapshot, and a `/compact`'s boundary, summary and caveat. A compaction inside the chosen turn stays. `sessionId`, and a `session_id` that names the source, are the new id. The copy holds only the main transcript: the subagent files and offloaded tool results under the source's `<id>/` folder stay with the source. `/rewind` backups live in `~/.claude/file-history/<session id>/`, and a fork with a new id has none: it cannot rewind file edits made before the cut.

Not measured:

- a resume of a copy cut across a compaction boundary;
- subagent transcripts and offloaded tool results of the source, read from a copy;
- a shared `slug` (the plan file name) between the source and the copy;
- forking a running source mid-turn, which can leave a `tool_use` with no result at the cut;
- `queue-operation` enqueue lines written mid-turn for a message typed while Claude works;
- very long sessions.

## Extra folders

A session must read the files a person uploads through the panel. They live in a folder under the agent's state directory, outside the session's working folder.

- `--add-dir <folder>` asks for trust whenever the folder is not trusted itself, not under a trusted parent in `~/.claude.json` and not inside the session's working folder. The dialog says "Adding a new directory", and Esc ends `claude` with status 1. The answer is not stored, so it asks on every start.
- `--settings '{"permissions":{"additionalDirectories":["<folder>"]}}'` grants the folder with no dialog, on start, resume and fork. Its `permissions` merge with those of other sources instead of replacing them.
- Two `--settings` flags keep only the last, so the agent passes one.

The agent uses the `--settings` form for every start, resume, fork and scheduled run.

## Transcripts

A transcript is a JSONL file at `~/.claude/projects/<folder>/<session id>.jsonl`, where `<folder>` is the working folder with every `/` and `.` replaced by `-`. A subagent has `<session>/subagents/agent-<agentId>.jsonl` and `agent-<agentId>.meta.json` (`agentType`, `toolUseId`, `description`, `model`, `finished` and more). A teammate's meta file has `name`, `teamName` and `taskKind: in_process_teammate` and no `toolUseId`; the `Agent` call that started it carries the same `name` in `input.name`, in the lead's transcript or in the file of the subagent that called it. A session in a git worktree has the worktree's own transcript folder, not the repository's, and `--resume <id>` from the worktree finds it.

Entry shapes the chat reader depends on:

- `assistant` lines hold one content block each (`text`, `tool_use`, `thinking`), sharing `message.id` within a response. A thinking block is `{type: "thinking", thinking: "", signature}` with `thinkingDisplay: "updates"` and `thinkingDurationMs`.
- `user` lines hold a string (a prompt or meta text) or blocks (`tool_result`, `text`). A `tool_result` line has `toolUseResult` (structured), `sourceToolAssistantUUID` (the `uuid` of the `tool_use` line) and the answer to a dialog: `permissionDecision {decision: accept|reject, source: user_temporary|user_permanent|user_reject|config, grantScope: once|session}`, `toolDenialKind` (`user-rejected` or `automode-blocked`), `toolDenialBeforeRun`, `userFeedback`.
- `isMeta` user lines hold `<system-reminder>` and `<local-command-caveat>` text.
- `system` lines have a `subtype`: `stop_hook_summary`, `turn_duration`, `compact_boundary`, `local_command` and `informational`.
- `attachment` lines have a `type`, for example `hook_success`, `environment`, `model`, `skill_listing`, `plan_mode`, `edited_text_file`.
- `ai-title` is `{aiTitle, sessionId}`, rewritten after every turn. `last-prompt` is `{lastPrompt, leafUuid, sessionId}`; the first line of a file is a `last-prompt` with only `leafUuid`.
- A large tool result is offloaded: `tool_result.content` is a `<persisted-output>` block naming a file under `<session>/tool-results/`, and `toolUseResult` has `persistedOutputPath` and `persistedOutputSize`.
- Subagent lines have `isSidechain: true`, an `agentId`, the parent `sessionId`, and a first `parentUuid` of null. A subagent's completion returns as a `queue-operation` enqueue and dequeue pair plus a `<task-notification>` user prompt.
- `/compact` keeps the session id and file: `SessionStart` has `source` `compact`, a `system` `compact_boundary` entry carries `compactMetadata`, and a `user` line with `isCompactSummary` follows.
- `/clear` starts a new session id and a new file, and the old file stays.

## Git worktrees

A session can run in `<repo>/.claude/worktrees/cs-<id>` on branch `wm/cs-<id>`, created with `git worktree add`, with `/.claude/worktrees/` added to the repository's `info/exclude`. Claude Code writes nothing into the worktree. The repository's committed hooks run there, and a worktree inside a trusted repository inherits its trust.

`git worktree remove` refuses a worktree holding modified or untracked files ("contains modified or untracked files, use --force to delete it", exit 128) and removes a clean one with exit 0, keeping the branch. Whether a worktree has changes can be decided with `git status --porcelain` (empty) and `git rev-list --count <base>..<branch>` (0). The transcript folder stays after a removal.

## cswap

`cswap list --json` takes about 0.1 seconds and prints no update notice (`cswap status` prints one first). On 0.29.0 it prints an object `{schemaVersion, activeAccountNumber, accounts, unclaimedCredentials}`. An account has `number`, `email`, `organizationName`, `organizationUuid`, `isOrganization`, `active`, `usageStatus` (`ok` or `relogin_required`), `usage`, `usageFetchedAt`, `usageAgeSeconds`, `loginExpiresAt`, `lastGoodUsage`, `lastGoodFetchedAt` and `lastGoodAgeSeconds`. `usage` is null when `relogin_required`; otherwise it has `fiveHour {pct}`, `sevenDay {pct, resetsAt, ...}` and `scoped[]`. There is no alias key, and `organizationName` can hold the email address, so it counts as personal data.

Accounts per session (`agent/wm_agent/cswap.py`, `agent/wm_agent/commands.py`). These are the expected behaviour of cswap 0.29.0, checked in the tests only with a fake `cswap`; a run on a real Mac has yet to confirm them:

- `cswap switch <n>` changes the account of every `claude` on the Mac, also a headless `claude -p` that is running: its next request goes out as account `<n>`, with no restart. A session not pinned to an account follows it this way.
- `cswap run <n> --share-history -- claude -p ...` runs that one `claude` on account `<n>` and leaves the Mac's active account as it is. With `--share-history` its transcript is written under `~/.claude/projects`, where the chat, the history list, resume and the fork cut read it. cswap may start `claude` as its own child, so the bridge starts its child in a process group of its own and a stop signals the whole group.

No cswap command reports whether auto-switching runs. `pgrep -fl 'cswap auto'` misses the engine when the menu-bar app hosts it; the app's `menubar_settings.json` holds `auto_switch_enabled`.

## Terms of use

Claude Code's legal page lets a subscriber sign in to the unmodified `claude` binary, and states that the plan limits assume ordinary individual use of Claude Code and the Agent SDK; its restrictions are on a third party that offers Claude login or routes other users' requests through plan credentials. Mooring runs the owner's own `claude` on the owner's own Macs, signed in as the owner: it starts the binary the owner installed, with the owner's login, and offers its panel and bot to no one else. In `-p` mode an `ANTHROPIC_API_KEY` in the environment wins over the subscription and bills the API, so the agent removes it from the session's environment unless the Mac's `claude_api_key` is on, and `--bare` (which never reads the subscription login) is never passed. Sources: [legal and compliance](https://code.claude.com/docs/en/legal-and-compliance), [authentication](https://code.claude.com/docs/en/authentication) and [headless](https://code.claude.com/docs/en/headless). The terms can change; the owner's own reading of them decides.
