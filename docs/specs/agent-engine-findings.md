# Agent engine: findings from the real CLIs

What the coding agents actually send and accept when they run headless, recorded by hand on a Mac on 2026-12-04 against a throwaway git repository. It is the factual base for the agent contract spec ([#88](https://github.com/v-murygin/tether/issues/88)) of the agent engine ([#86](https://github.com/v-murygin/tether/issues/86)). Samples are trimmed; ids, paths and accounts are replaced.

Versions: Claude Code 2.1.337, Codex CLI 0.151.0, Hermes Agent 0.23.4, cswap 1.4.0. agy and OpenCode were not installed and are not covered yet.

## Summary

| Need | Claude (`claude -p` stream-json) | Codex (`codex app-server`) | ACP (Hermes) |
|---|---|---|---|
| Turn in, events out | yes | yes | yes |
| Approval request and answer | `can_use_tool` control request | `item/*/requestApproval` server request | `session/request_permission` for edits; shell commands not gated |
| Questions (AskUserQuestion) | yes, through `can_use_tool` | `item/tool/requestUserInput` in the schema, not exercised | not exercised |
| Plan mode | yes, `ExitPlanMode` through `can_use_tool` | no plan mode; read-only sandbox | mode is a config option |
| Interrupt | `interrupt` control request | `turn/interrupt` | `session/cancel` (not exercised) |
| Live mode change | `set_permission_mode` | per `turn/start` | `session/set_config_option` |
| Live model change | `set_model`, the Mac's default stays | per `turn/start` | config option `model` |
| Resume | `--resume <id>` | `thread/resume` | `loadSession` and `resume` capabilities |
| Fork | `--resume <id> --fork-session` | `thread/fork` | `fork` capability |
| Chosen session id | `--session-id <uuid>`, also on a fork | no | no |
| Usage limits | `get_usage` control request, `rate_limit_event` per turn | `account/rateLimits/read`, `account/rateLimits/updated` | `usage_update` (context size only) |
| Account | `initialize` response; `cswap run N --` per process | `account/read`; one per `CODEX_HOME` | provider config |
| Status | message stream, `result` per turn | `thread/status/changed` with `waitingOnApproval` | updates, prompt response at turn end |

Every agent's own hooks still fire in headless mode: Claude ran the hooks from `~/.claude/settings.json`, Codex ran the hooks from `~/.codex/hooks.json` and reported them as `hook/started` and `hook/completed`.

## Claude Code

Command: `claude -p --input-format stream-json --output-format stream-json --verbose --permission-prompt-tool stdio --permission-mode <mode> --model <model>`, one long-lived process per session. Messages are one JSON object per line in both directions.

**Start.** The client sends `{"type":"control_request","request_id":"r1","request":{"subtype":"initialize","hooks":null}}`. The response carries:

- `commands`: every slash command, skill and plugin command with its description (298 on the test Mac)
- `agents`, `output_style`, `available_output_styles`
- `models`: value, resolved model, display name, `supportsEffort`, `supportedEffortLevels`
- `account`: email, organization, `subscriptionType`
- `pid`, `claude_code_version`, `current_permission_mode`, `session_state`, `capabilities`

Then a `system` message with `subtype: init` gives `session_id`, `model` and `permissionMode`. Without `--permission-mode` the session takes the Mac's default mode.

**A turn.** The client sends `{"type":"user","message":{"role":"user","content":"..."},"parent_tool_use_id":null,"session_id":"default"}`. Out come `assistant` messages (text, thinking and tool_use blocks), `user` messages with tool results, `system` messages (`thinking_tokens`, `task_summary`, `status`, `commands_changed`, `post_turn_summary`, `hook_started`, `hook_response`), a `rate_limit_event`, and one `result` at the end with `subtype`, `is_error`, `num_turns`, `total_cost_usd` and `session_id`.

**Approvals.** A tool that needs permission arrives as a control request:

```json
{"type":"control_request","request_id":"<id>","request":{"subtype":"can_use_tool","tool_name":"Bash","input":{"command":"touch denied.txt","description":"..."}}}
```

The client answers allow with `{"type":"control_response","response":{"subtype":"success","request_id":"<id>","response":{"behavior":"allow","updatedInput":{...}}}}`, or deny with `"behavior":"deny","message":"..."`. The deny message reaches the model as the tool result. Tools the Mac's permission rules already allow (here `ls -la`, `date`) run without a request; a mode such as `acceptEdits` lets edits through without one.

**Questions.** AskUserQuestion arrives as `can_use_tool` with `input.questions[]` (question, header, options with label and description, multiSelect). The answer is an allow whose `updatedInput` adds `"answers": {"<question>": "<label>"}`; the model then sees "Your questions have been answered".

**Plan mode.** In `--permission-mode plan` the model writes its plan under `~/.claude/plans/` and calls `ExitPlanMode`, which arrives as `can_use_tool` with `input.plan`. On allow, a `system` `status` message reports `permissionMode: default` and the model goes on to implement.

**Interrupt.** `{"subtype":"interrupt"}` ends the turn with a `result` of `subtype: error_during_execution`; the same process takes the next prompt normally.

**Live changes.** `{"subtype":"set_permission_mode","mode":"acceptEdits"}` answers `{"mode":"acceptEdits"}` and emits a `status` message. `{"subtype":"set_model","model":"sonnet"}` answers `{"model":"claude-sonnet-5-5"}` and emits a new `init`. The `model` key in `~/.claude/settings.json` did not change, unlike `/model` typed in the TUI.

**Resume and fork.** A new process with `--resume <id>` keeps the conversation and the session id. `--resume <id> --fork-session` gives a new session id with the conversation; adding `--session-id <uuid>` sets that id.

**Slash commands.** Typed as a user message they run and answer as an `assistant` text with a `result` of zero turns. `/context`, `/cost` and `/compact` work. Commands that open a menu in the TUI answer in text instead: `/mcp` gives a server count and points to the terminal, `/model` gives usage and the model list, `/config` takes `key=value`.

**Usage.** `{"subtype":"get_usage"}` answers `subscription_type`, `rate_limits.five_hour` and `rate_limits.seven_day` (each `utilization`, `resets_at`), `extra_usage`, and `limits[]` (kind, percent, resets_at, severity). Each turn also emits:

```json
{"type":"rate_limit_event","rate_limit_info":{"status":"allowed","rateLimitType":"five_hour","resetsAt":0,"unifiedWindows":{"five_hour":{"utilization":0.63,"status":"allowed"},"seven_day":{"utilization":0.15,"status":"allowed"}}}}
```

The event for a hit limit was not reproduced; `status` is the field to watch.

**Accounts.** `cswap run <N> -- claude -p ...` runs the process as account N while the Mac's active account stays as it is; the `initialize` response showed the other account. Two sessions can run on two accounts at once. Switching the account of a running process was not tried, because it changes the account of every session on the Mac.

**Terms.** The Claude Code legal page allows a subscriber to sign in to the unmodified binary, and states that plan limits assume ordinary individual use of Claude Code and the Agent SDK; the restrictions there are on third parties offering Claude login or routing other users' requests through plan credentials. An `ANTHROPIC_API_KEY` in the environment wins over the subscription in `-p` mode and bills the API, so the launcher must not pass one. `--bare` never reads the subscription login. Source: [legal and compliance](https://code.claude.com/docs/en/legal-and-compliance), [authentication](https://code.claude.com/docs/en/authentication), [headless](https://code.claude.com/docs/en/headless).

## Codex

Command: `codex app-server`, JSON-RPC over stdio, one object per line, without the `jsonrpc` field. `codex app-server generate-json-schema --out <dir>` writes the full schema of the installed version.

**Start.** `initialize` with `{"clientInfo":{"name":"...","version":"..."}}`, then the notification `initialized`. `account/read` gives the account type, email and `planType`. `model/list` gives the models the account may use, with `supportedReasoningEfforts` and `isDefault`.

**A thread and a turn.** `thread/start` takes `cwd`, `approvalPolicy` (`untrusted`, `on-request`, `never`, or a granular object), `sandbox` (`read-only`, `workspace-write`, `danger-full-access`) and `model`; it returns `thread.id`. `turn/start` takes `threadId` and `input: [{"type":"text","text":"..."}]` and may override `approvalPolicy`, `sandboxPolicy`, `model` and `effort` for this and later turns. Out come `turn/started`, `item/started` and `item/completed` (types `userMessage`, `reasoning`, `agentMessage`, `commandExecution`), deltas, `thread/tokenUsage/updated`, `account/rateLimits/updated`, `thread/status/changed` (`active`, `idle`, `systemError`) and `turn/completed` with `status` `completed`, `failed` or `interrupted`.

**Approvals.** With `untrusted` + `read-only`, each command raises `thread/status/changed` with `activeFlags: ["waitingOnApproval"]` and a server request:

```json
{"id":0,"method":"item/commandExecution/requestApproval","params":{"kind":"command","threadId":"<t>","turnId":"<u>","itemId":"exec-<x>","command":"/bin/zsh -lc \"printf 'hello' > codex.txt\""}}
```

The answer is `{"id":0,"result":{"decision":"accept"}}`; other decisions are `acceptForSession`, `decline`, `cancel` and an exec-policy amendment. After the answer, `serverRequest/resolved` follows. A decline reaches the model, which reports the command as rejected. Other server requests in the schema: `item/fileChange/requestApproval`, `item/permissions/requestApproval`, `item/tool/requestUserInput`, `mcpServer/elicitation/request`.

**Interrupt, resume, fork.** `turn/interrupt` with `threadId` and `turnId` ends the turn as `interrupted`. `thread/resume` with the thread id kept the conversation. `thread/fork` returns a new thread id with the conversation.

**Limits.** `account/rateLimits/read` gives `primary` (300-minute window) and `secondary` (10080-minute window), each with `usedPercent` and `resetsAt`, plus `credits`. The same arrives as `account/rateLimits/updated` during a turn.

**Pitfalls.**

- The thread takes `model` from `~/.codex/config.toml` unless the client passes one. A model the account may not use fails the turn with an `error` notification (HTTP 400, "not supported when using Codex with a ChatGPT account") and `turn/completed` with `status: failed`.
- A forked thread does not inherit the parent's model; it falls back to the config.
- MCP servers that fail to start write errors to stderr; the session still works.
- The protocol is marked experimental. 0.151 already has every method above; pin the version and keep the schema of the pinned version.

## ACP: Hermes

Command: `hermes acp`, JSON-RPC 2.0 over stdio.

- `initialize` with `protocolVersion: 1` answers `agentCapabilities` (`loadSession`, image prompts, session `fork`, `list`, `resume`) and `authMethods`.
- `session/new` with `cwd` and `mcpServers` returns a session id and emits `available_commands_update` (the agent's slash commands), `session_info_update` (a title), `config_option_update` and `usage_update` (context size).
- Config options carry the mode (`edit_approval_policy`: `ask`, `workspace_session`, `session`), the model (a list of provider-prefixed models) and the reasoning effort.
- `session/set_config_option` with `configId: "model"` and a value such as `openrouter:openrouter/free` changes the model of that session only; the default in the Hermes config stays. A new `usage_update` then reports the model's context size.
- A failed turn comes as a message chunk with the provider's reason, and `session/prompt` answers a JSON-RPC error with `data.details: admitted_turn_failed`. Seen: a configured model the provider no longer serves (404), an OpenRouter account whose data policy refuses free models that train on prompts (404 "guardrail restrictions and data policy"), and free models that were rate limited.
- With OpenRouter's free router (`openrouter/free`) a turn works: thought and message chunks, `tool_call` and `tool_call_update` updates (kind `read`, `edit`, `execute`, a title, the command or path), `usage_update`, and the `session/prompt` result `{"stopReason":"end_turn","usage":{...}}`.
- A file edit raises `session/request_permission` with the tool call (kind `edit`, the diff) and the options `allow_once` and `deny`; answering `{"outcome":{"outcome":"selected","optionId":"allow_once"}}` applies it.
- A shell command did not raise a permission request in the `ask` mode; the option is an edit approval policy. Commands are not gated over ACP, so the adapter cannot enforce a mode for them.
- Hermes brings its own memory and persona into the session (it answered in the language its memory names).

## Supervision through tmux

A small bridge ran in a pane on a private tmux socket: it owns the agent process (`claude -p` stream-json) and serves its stdio on a 0600 unix socket to one client at a time, keeping the agent's output while no client is connected. The test client sent a prompt and disconnected one second into the turn; the turn finished without it; four seconds later a new client connected, received the 17 buffered lines including the `result`, and its follow-up prompt got an answer that used the first turn's context. The agent process outlives the client, which is what a restart of the Tether agent needs.

## Open items for the spec

- The event for a hit usage limit, in Claude and in Codex.
- A Claude session's behaviour when the Mac's account switches under it.
- agy and OpenCode over ACP; a denied edit in Hermes; whether Hermes can be made to ask before shell commands.
- Codex questions (`item/tool/requestUserInput`) and file change approvals.
