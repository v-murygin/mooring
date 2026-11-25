# Claude Code facts

Tether drives Claude Code through its hooks, its transcript files and its terminal, none of which is a stable API. This page records what Tether measured and now relies on. Each fact below is observed behaviour of the CLI, and the code that depends on it is named, so a Claude Code upgrade can be checked against this page.

Measured on `claude` 2.1.329 and 2.1.330, `tmux` 3.7c, `cswap` 0.29.0, with the sessions in 200x50 panes of a tmux server started by a LaunchAgent. When a new Claude Code release changes one of these facts, change the code and this page together. [Dialog keys](dialog-keys.md) holds the keystroke tables for every dialog.

## Hooks

Every hook payload carries `session_id`, `cwd`, `transcript_path` and `hook_event_name`. Tether registers hooks for `SessionStart`, `UserPromptSubmit`, `PermissionRequest`, `PermissionDenied`, `PostToolUse`, `PostToolUseFailure`, `Elicitation`, `ElicitationResult`, `Notification`, `Stop`, `StopFailure` and `SessionEnd`, plus `PreToolUse` for `AskUserQuestion` only. `tether hook` keeps an allowlist of these fields and drops the rest (see [the spool](protocol.md#the-spool)).

| Event | Fields Tether uses or the CLI sends |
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

A `background_tasks` entry, on `Stop` and `SubagentStop`, is `{id, type, status, description, agent_type}` where `type` is `subagent` or `workflow`; the list is empty when none runs.

### What fires and what does not

- A dialog answered No, or dismissed with Esc, fires no hook: no `PostToolUse`, no `PermissionDenied`, no `Stop`. The agent removes the waiting markers of a dialog it answered itself, because no event will.
- `PermissionDenied` fires only for an auto-mode classifier denial.
- Some dialogs fire no hook and no `Notification` at all, for example the "Teach auto mode about your environment?" dialog after a turn. A waiting marker cannot see it, so a message typed with Enter at that moment answers it.
- A confirmation for `/model` fires no hook.

### Notifications

| `notification_type` | Message |
|---|---|
| `permission_prompt` | "Claude needs your permission" (tool dialogs and `AskUserQuestion`), "Claude Code needs your approval for the plan" (`ExitPlanMode`), "A sandboxed command needs network access" |
| `idle_prompt` | "Claude is waiting for your input", 60 seconds after `Stop` |
| `elicitation_dialog` | "Claude Code needs your input" |
| `elicitation_response` | `Elicitation response for server "<name>": <action>` |

`permission_prompt` and `elicitation_dialog` arrive about 6 seconds after the request they announce.

## Terminal

- **Typing.** A message is typed with `tmux send-keys -l -- <text>` and then `\r`, with no gap and no bracketed paste. The text and the Enter can be two separate sends, and a multi-line message is one `UserPromptSubmit` whose `prompt` holds the newline. A typed `/command args` or `@path` submits exactly as typed and attaches the file.
- **Dialogs.** A digit in a numbered menu selects and confirms at once; Enter confirms the highlighted row, which is the first when the menu opens. Free-text rows need the digit, then the text, then Enter as separate sends. The tables are in [dialog keys](dialog-keys.md), and `core/wm_core/dialog_keys.py` encodes them; a test reads the table so the two cannot disagree.
- **Ghost text.** After a turn the input box can show a dim suggestion. It is not input: it is not submitted and typed text replaces it. Anything that reads the input box must ignore dim text.
- **Folder trust.** A folder Claude Code has not worked in opens a dialog with `No, exit` (the default) and `Yes, I trust this folder`; accept with Down then Enter. No hook fires before it.

## Permission modes

The CLI accepts `--permission-mode` `acceptEdits`, `auto`, `bypassPermissions`, `manual`, `dontAsk` or `plan`. The payload's `permission_mode` is `default` (for `manual`), `plan`, `acceptEdits`, `auto` or `bypassPermissions`. `bypassPermissions` needs `--allow-dangerously-skip-permissions` as well.

Shift+Tab (the literal `\x1b[Z`) cycles the mode:

| Session started with | Cycle |
|---|---|
| any mode, no bypass flag | manual, acceptEdits, plan, auto, then manual again |
| `bypassPermissions`, or with `--allow-dangerously-skip-permissions` | manual, acceptEdits, plan, bypassPermissions, auto, then manual again |
| `dontAsk` | leaves on the first press to manual and never returns; after that the first row's cycle applies |

The footer is the last non-blank line of the screen, and its left part names the mode. `agent/wm_agent/modeswitch.py` matches these substrings in that line:

| Mode | Footer contains |
|---|---|
| manual | `manual mode on` |
| acceptEdits | `accept edits on` |
| plan | `plan mode on` |
| auto | `auto mode on` |
| bypassPermissions | `bypass permissions on` |
| dontAsk | `don't ask on` |

During a turn the hint after the mode changes (`esc to interrupt`), but the mode words stay. The same line can also carry `· ← for agents`, `· /tasks to see subagents`, `· ctrl+t to hide tasks`, an effort indicator on the right, or a tmux focus-events hint. 0.3 seconds after a press the footer shows the new mode, and presses sent back to back each move one step; the worst distance is 4 presses.

A press writes no transcript entry. The next prompt's `user` entry carries `permissionMode`, as does `UserPromptSubmit.permission_mode`. `permission-mode` entries are metadata Claude Code appends at its flush points (after a turn's first request, at a turn's end, at exit), not when the mode changes: a press during a turn shows up in the block written at that turn's end, and a press while idle shows up with the next prompt. The panel shows the mode the agent acked until a newer entry arrives.

## Models and effort

- **Context window.** `/context` reports a 1M-token window for `claude-opus-5-5`, `claude-fable-5-2`, `claude-sonnet-5-5` and `claude-haiku-5-5`; the transcript's model id carries no `[1m]` suffix. The panel's table (`panel/web/src/lib/contextWindow.ts`) treats those four ids and any id ending in `[1m]` as 1,000,000 and any other id as 200,000.
- **Switching.** Typing `/model <alias>` works but asks for confirmation mid-conversation, and it writes `"model"` into the user's `~/.claude/settings.json` as the default for every new session on that Mac, even when the session was started with `--setting-sources project,local`. `/effort` saves a default the same way. Tether therefore has no model or effort switch for a live session: it sets both at start, resume and fork. Effort is readable without typing: assistant entries carry `effort` and `perTurnEffort`, and hooks carry `effort {level}`.
- **Todos.** Claude Code 5.x models have no todo tool unless `CLAUDE_CODE_ENABLE_TODO_TOOLS=1` is set in the session's environment, which the agent does for every session it starts. The tools are then `TaskCreate` (input `{subject, description, activeForm}`; the result's `task.id` is `"1"`, `"2"`, ... in creation order) and `TaskUpdate` (input `{taskId, status}`; statuses `pending`, `in_progress`, `completed`). Older models use `TodoWrite`. The panel rebuilds the list from whichever the transcript holds, the newest source winning.

## Environment of a child process

Claude Code 2.1.x, its hooks and an IDE's terminal set names in the environment of a process (a Bash tool call, a hook, a shell) that belong to one session: `CLAUDECODE`, `CLAUDE_CODE_ENTRYPOINT`, `CLAUDE_CODE_SESSION_ID`, `CLAUDE_PID`, `CLAUDE_CODE_CHILD_SESSION`, `CLAUDE_CODE_CHILD_NOTES_DIR`, `CLAUDE_CODE_MESSAGING_SOCKET`, `CLAUDE_CODE_MESSAGING_TOKEN`, `CLAUDE_CODE_SESSION_ATTENDED`, `CLAUDE_CODE_EXECPATH`, `CLAUDE_CODE_VERSION`, `CLAUDE_EFFORT`, `CLAUDE_PLUGIN_DATA`, `CLAUDE_PLUGIN_ROOT`, `CLAUDE_PROJECT_DIR`, `CLAUDE_ENV_FILE`, `CLAUDE_CODE_SSE_PORT` and `AI_AGENT` (`claude-code_<version>_agent`). `CLAUDE_PROJECT_DIR`, `CLAUDE_ENV_FILE` and `CLAUDE_PLUGIN_ROOT` are set for hooks, and `CLAUDE_CODE_SSE_PORT` by an IDE's terminal. These are the names Tether removes, with its own `WM_LAUNCHER_PID`, from the environment a session inherits (see [Sessions](../sessions.md#tmux)); the list is not every name a Claude Code version may set. Tether sets none of them itself: effort travels as `--effort`.

## Starting, resuming and forking

| Goal | Command | Result |
|---|---|---|
| New session | `claude [prompt] --session-id <uuid> [-n <title>] ...` | `SessionStart` `source` `startup` |
| Continue a conversation | `cd <cwd from the transcript> && claude "<message>" --resume <id>` | Keeps `<id>`; `source` `resume`. `--resume` must run in the conversation's folder |
| Fork | `claude [prompt] --resume <id> --fork-session --session-id <new> [-n <title>] ...` | A new id with the history copied, `source` `fork`. The source file is untouched, so the source may be running |

`--resume <id> --session-id <uuid>` without `--fork-session` exits 1 with "--session-id with --continue or --resume also needs --fork-session". The agent adds `--model`, `--effort`, `--permission-mode` and the folder grant below to each of them (`agent/wm_agent/argv.py`).

### Forking from a message

Measured on `claude` 2.1.332 with a three-turn conversation made with `-p`:

- Before each prompt the transcript has a `queue-operation` enqueue and dequeue pair, then the `user` line. Of the lines that conversation held, only `user`, `assistant` and `attachment` lines carried `uuid` and `parentUuid`, and every line carried `sessionId`. Its other line types were `session-owner`, `data-flow-records`, `atis-latch`, `last-prompt`, `api-request-shape`, `api-request-blob`, `api-request`, `cost-state` and `mode`.
- A copy of a transcript cut before the `queue-operation` lines of a later prompt, with `sessionId` rewritten on every line and saved as `<new id>.jsonl` in the folder's project folder, resumes with `claude --resume <new id>`, interactively and with `-p`. The conversation ends with the last kept turn: the later prompts are gone from the screen and from the model's context.
- A resume of such a copy keeps the copy's id: new turns are appended to `<new id>.jsonl`, and no other file is made. The source file is untouched.
- `--resume-session-at <message uuid>` cuts a resumed conversation too, but only with `-p`, so an interactive session cannot use it.

The recorded interactive sessions (2.1.329, `agent/tests/fixtures/transcripts/`) hold more:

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
- Two `--settings` flags keep only the last. A `tether run` session whose owner passed their own `--settings` therefore gets no grant, and its first read of an attachment asks.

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

No cswap command reports whether auto-switching runs. `pgrep -fl 'cswap auto'` misses the engine when the menu-bar app hosts it; the app's `menubar_settings.json` holds `auto_switch_enabled`.
