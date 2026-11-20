# Spike results

Date: 2026-11-20 (one day, one MacBook). Versions: `claude` 2.1.329, `tmux` 3.7c, `cswap` 0.29.0, `uv` 0.12.23, Python 3.13.6.
Setup: a tmux server `-L wm-spike` started by a LaunchAgent in `gui/<uid>` (`XPC_SERVICE_NAME` set in its global environment, server ppid 1); every recorded session ran in a pane of it, in a neutral scratch folder (written `/work/project` in the fixtures), model sonnet, with a recorder hook for 15 events. The raw spool, screens and logs are not committed; the fixtures below are.

Rows use the numbering of the plan's spike gate table. Each row: result, evidence (summarized), observed, decision, tasks changed. An em-dash in a quoted CLI string is written `\u2014`.

## Rows

Row 1: PASS
Evidence: 172 recorded events of lane sp1 (hook fixtures 01-60).
Observed: hooks fire in a pane of the launchd-started server with the documented fields. Field names per event are in "Facts for builders". `notification_type` is the key. `source`: `startup`, `clear`, `resume`, `fork`, `compact`. `reason`: `clear`, `prompt_input_exit`, `other` (tmux `kill-session`). `background_tasks` is a list on every `Stop` and `SubagentStop` (`[]` when none). `PermissionRequest` carries no `tool_use_id`. `StopFailure`: no event in any lane. Two internal events: a `UserPromptSubmit` whose `prompt` starts `<task-notification>` arrives when a background subagent finishes (no owner input; fixture 52); a `SubagentStop` with `agent_type` `""` and an `agent_id` no `SubagentStart` announced follows about 0.6-1 s after nearly every `Stop` (fixture 23). The Agent tool always launches async in 2.1.329 (`tool_response.isAsync` true, `status` `async_launched`; fixture 44); the TUI shows "Waiting for 1 background agent to finish".
Decision: default kept; A2's allowlist and C4's field reads use the names in "Facts for builders". C4 treats a `<task-notification>` `UserPromptSubmit` and a `SubagentStop` with empty `agent_type` as internal.
Tasks changed: A2, C4

Row 2: PASS
Evidence: `ppid_chain` of all 172 sp1 events.
Observed: chain = `[claude (pid = the pane's pane_pid), tmux server (ppid 1)]` for every event, including events from inside a subagent (parent = the main `claude` pid). No `sh`/`zsh` between: the pane pid IS the `claude` process. The recorder shim used `exec`; a shim without `exec` adds itself as the parent.
Decision: default kept (hook parent = the `claude` pid; A2 builds the ancestor walk anyway).
Tasks changed: none

Row 3: FAIL (AskUserQuestion and ExitPlanMode only)
Evidence: byte compare of `PermissionRequest` vs the following `PostToolUse`/`PostToolUseFailure` per session, tool_name and agent_id (fixtures 07/21, 28/29/32, 09/20, 11/54, 17/22/60, 58/47/48, 57).
Observed: `tool_input` identical for Bash, Edit, Write, MCP tools (incl. a `PostToolUseFailure` after Allow), Bash `exit 3` (`PostToolUseFailure`), and Bash inside a subagent (`agent_id`, `agent_type` equal on PreToolUse, PermissionRequest, PostToolUse). Differs: AskUserQuestion (`PostToolUse.tool_input` adds `answers` `{question: label}` and `annotations` `{}`); ExitPlanMode unedited (`PermissionRequest` `{plan, planFilePath}`, `PostToolUse` `{}`); ExitPlanMode edited with ctrl+g (`PostToolUse` `{plan: <edited text>}`, no `planFilePath`). `PreToolUse.tool_input` == `PermissionRequest.tool_input` in every case. `PermissionRequest` has no `tool_use_id`.
Decision: fallback applied - C4's `(agent_id, tool_name)` match (oldest open request of the same agent and tool) is the rule; an exact `tool_input` match holds only for Bash, Edit, Write and MCP tools.
Tasks changed: A2, C4

Row 4: PASS (both halves)
Evidence: a piped detached pane's log, fixtures 04, 05, 18.
Observed: detached half - no tmux client attached, `pipe-pane` streaming: `PermissionRequest` 1.5 s after the dialog drew, `Notification` `permission_prompt` "Claude needs your permission" 6.1 s after `PermissionRequest` (about 6 s in every detached session). Sandbox half - `curl -sI https://example.com` in the sandboxed folder: `PreToolUse` Bash, NO `PermissionRequest`, `permission_prompt` "A sandboxed command needs network access" 6.4 s later; dialog "Network request outside of sandbox", options `1. Yes` / `2. Yes, and don't ask again for example.com` / `3. No, and tell Claude what to do differently (esc)`.
Decision: default kept (C4 rule 9: `permission_prompt` is the signal).
Tasks changed: none

Row 5: PASS
Evidence: fixtures 34-40, 49-50, 53, 55-56.
Observed: `Elicitation` fires with `mcp_server_name`, `message`, `mode` (`form`), `requested_schema`; NO `elicitation_id`. `Notification` `elicitation_dialog` "Claude Code needs your input" about 6 s after it. On answer: `ElicitationResult` with `mcp_server_name`, `mode`, `action` (`accept`/`decline`/`cancel`), `content` (`{"color": "green"}`, `{"confirm": true}`), then at the same instant `Notification` `elicitation_response` ("Elicitation response for server \"probe1\": accept"), then `PostToolUse`. Order: PreToolUse, PermissionRequest, permission_prompt, Elicitation, elicitation_dialog, ElicitationResult, elicitation_response, PostToolUse. A server-side schema error (an `enum` from a `Literal` under `mcp<2`) ends as `PostToolUseFailure` with no Elicitation.
Decision: default kept. Elicitation has no id: pair `Elicitation`/`ElicitationResult` by `(session_id, mcp_server_name)` (or `prompt_id`); `elicitation_response` is a Notification type to ignore or use as the clear signal.
Tasks changed: A2, C4, C7

Row 6: FAIL
Evidence: two manual-mode sessions (Bash dialog answered Esc in one, "4. No" in the other), 258 s and 294 s watched; lane sp3's dialog runs.
Observed: after Esc or a manual Deny NO hook fires: no `idle_prompt`, no `Stop`, no `PermissionDenied`, no `PostToolUseFailure`. The screen shows "Interrupted · What should Claude do instead?" (Bash, MCP) or "Rejected update to <file>" (Edit). The transcript's `tool_result` entry carries `toolDenialKind` `user-rejected`, `toolDenialBeforeRun` true, `is_error` true. The next prompt gives `UserPromptSubmit` then `Stop` as usual. `PermissionDenied` fired once in the whole spike, for an auto-mode classifier denial (`permission_mode` `auto`, `reason` "[Destructive or Unwanted Actions]"). After a normal `Stop`, `idle_prompt` fires 60 s later.
Decision: fallback applied - clear permission and notify kinds on the next `UserPromptSubmit` (or `SessionEnd`) only. The `Stop` clause of the fallback does not apply (a manual Deny ends the turn with no `Stop`): C4 rule 11's `stop_after_manual_deny` clause, C4 `test_stop_after_a_manual_deny_clears_the_permission_marker` and A2 `test_markers_follow_core_clearing_rules`'s row `stop_after_manual_deny` are not built. A `<task-notification>` `UserPromptSubmit` (row 1) is not owner input.
Tasks changed: A2, C4

Row 7: PASS
Evidence: an AskUserQuestion left unanswered 142 s (fixtures 10, 11, 18, 54).
Observed: `Notification` `permission_prompt` "Claude needs your permission" 6.0 s after `PermissionRequest`; nothing else until the answer (no `idle_prompt`, no `elicitation_dialog`). After the answer: `PostToolUse`, `Stop`, `idle_prompt` 60 s later.
Decision: AskUserQuestion maps to `permission_prompt`; type and message are the same as a tool permission, so C4 tells them apart by the pending `tool_name` `AskUserQuestion` from `PreToolUse`/`PermissionRequest`.
Tasks changed: C4

Row 8: NOT OBSERVED
Evidence: none (no account was driven to its limit on purpose).
Observed: no `StopFailure` `rate_limit`, no `quota_auto_resume_*` Notification.
Decision: the outline's fallback "every `StopFailure` is paused, silent" goes to the owner at G4.
Tasks changed: C4 (after the owner's G4 decision)

Row 9: PASS (no `authentication_failed`)
Evidence: lane sp4's 34 recorded events over one switch away and one switch back, 6 prompts each in the 60 s after the switch.
Observed: no `StopFailure` in the 60 s after either switch; all 12 prompts ended in `Stop` with the expected `last_assistant_message`. Not observed: a switch away from an account whose token is already dead.
Decision: default kept - C3's `machines.switched_at` and C4's 60 s grace after a switch (the row-9-FAIL text) do not apply.
Tasks changed: C3, C4 (their row-9 conditional text is marked "does not apply")

Row 10: PASS
Evidence: one session started with `--session-id <uuid4>`, exited, resumed in a new pane.
Observed: `claude --session-id <uuid> "say hi"` -> `SessionStart` `source` `startup` with that id. After `/exit`, `claude "continue" --resume <uuid>` -> `SessionStart` with the same `session_id`, `source` `resume`, same `transcript_path`; the history is drawn. A resumed session in tmux shows a hint line "tmux focus-events off · add 'set -g focus-events on' to ~/.tmux.conf".
Decision: default kept (core follows `SessionStart`'s id; the id does not change on resume).
Tasks changed: none

Row 11: PASS
Evidence: four starts from one history id (row 10's).
Observed: `claude "msg" --resume <id>` (cwd = the conversation's cwd) keeps `<id>`, `source` `resume`. `claude "msg" --resume <id> --session-id <new>` exits 1: `Error: --session-id with --continue or --resume also needs --fork-session.` `claude "msg" --resume <id> --fork-session --session-id <new>` starts with `<new>`, `source` `fork`, a new transcript file with the history copied. `claude "msg" --resume <id>` from a sibling folder under the same git root finds the conversation, keeps `<id>`, runs with the new cwd, and appends to the ORIGINAL project dir's transcript; its `SessionStart.transcript_path` names a file in the new cwd's project dir that does not exist (later events carry the real path). A folder outside that git root was not tried.
Decision: default kept (pin cwd from the transcript, omit `--session-id`). A consumer that resumes from another cwd must not trust `SessionStart.transcript_path`.
Tasks changed: A4, A6 (the argv in "Facts for builders", verbatim)

Row 12: PASS
Evidence: fixture 11.
Observed: `PermissionRequest` fires for AskUserQuestion (`tool_input` `{questions: [...]}`, no `permission_suggestions`), 0.1 s after its `PreToolUse`. It also fires for ExitPlanMode (fixture 17).
Decision: default kept (the skip rule stays).
Tasks changed: none

Row 13: PASS
Evidence: one recorded session mid-conversation, `cswap switch` to another account and back, a prompt every 10 s for 60 s each way, account read from `/status` (email and Usage tab) and the status line; the owner's own repeated observation agrees.
Observed: `cswap switch <n>` rc 0 in 0.28-0.35 s, prints "Switched to Account-<n>", the running CLI sessions by folder, and "Restart Claude Code to apply immediately \u2014 otherwise the session can take up to ~30 seconds to pick up the new account." The session answered on the new account from the FIRST prompt after the switch (+10.5 s, both directions), no restart, same session id. That first turn writes a transcript `system` entry (subtype `informational`, `level` `warning`) "Claude can't use thinking from another organization ..." and shows it on screen; it is not a hook event. The first turn took 3.3 s against about 1.5 s for later ones. The status-line usage figure lags one prompt.
Decision: default kept (switch in place, no stop and resume).
Tasks changed: none

Row 14: PASS
Evidence: one session started with a positional skill prompt.
Observed: `claude "/wm-spike-skill go"` -> `UserPromptSubmit` `prompt` `/wm-spike-skill go`; the skill ran (`Write` of `skill-ran.txt` = `ready`).
Decision: recorded for plan 4.
Tasks changed: none

Row 15: FAIL (`-x` passes, `doctor` fails)
Evidence: two starts.
Observed: `claude -- "-x"` starts an interactive session with `UserPromptSubmit` `prompt` `-x`. `claude -- "doctor"` runs the `doctor` subcommand (exit 0, no session, no hook). `--` protects a leading dash, not a subcommand name.
Decision: default kept (A4 keeps the refusal rule).
Tasks changed: none

Row 16: PASS
Evidence: fixtures 47, 48, 58.
Observed: a subagent's `PreToolUse`, `PermissionRequest` and `PostToolUse` carry `agent_type` (`general-purpose`) and `agent_id` (17 hex chars, as in `SubagentStart`/`SubagentStop`). Main-thread events carry neither key. The subagent ran async (row 1).
Decision: recorded for plan 4.
Tasks changed: none

Row 17: PASS
Evidence: one session in bypass mode writing two files under `state/`.
Observed: `--permission-mode bypassPermissions --allow-dangerously-skip-permissions` -> `permission_mode` `bypassPermissions`; Bash and Write under `state/` ran with no dialog and no `PermissionRequest`. The test Mac's settings carry `skipDangerousModePermissionPrompt: true`; without it the one-time bypass-mode startup warning may show.
Decision: recorded for plan 4.
Tasks changed: none

Row 18: PASS
Evidence: 10 runs of 400 invocations (20/s for 20 s) of a throwaway uv tool, each with a `uv tool install --force` of the next git tag in the middle; 5 runs direct, 5 through an sh shim.
Observed: the swap took 0.13-0.43 s (warm cache 0.16-0.18 s, cold 0.38-0.43 s), rc 0, and every invocation more than 0.2 s after it ran the new version. Direct: 5 failures in 2000, all inside the swap window - 4x rc 127 `/bin/sh: <bin>: No such file or directory` (the bin link is removed and recreated), 1x rc 1 `importlib.metadata.PackageNotFoundError` (half-rebuilt venv). Shim (`exec` of the bin link, `exit 0` when missing): 5 failures in 2000 - 4x silent rc 0, 1x the same rc 1. No rc 2 in either mode. `uv cache clean <pkg>` blocks while other uv-launched processes (MCP servers) hold the cache lock.
Decision: default kept - the swap is clean and a hook fired during it loses only that event; the `state/bin/wm-hook` shim fallback is not needed (it loses as many events).
Tasks changed: none

Row 19: PASS
Evidence: 7 conversations in one folder (plain chat, Bash/Read/Edit, a subagent, `/clear`, a resume, `/compact`, a 200 KB tool result, thinking); transcript fixtures.
Observed: entry `type` counts: attachment 128, user 110, assistant 99, api-request 86, system 82, file-history-snapshot 61, api-request-blob 49, last-prompt 41, permission-mode 37, mode 36, session-owner 36, atis-latch 35, ai-title 31, tools-used 20, cost-state 15, api-request-shape 8, file-history-delta 4, agent-name 4, queue-operation 2; no `summary` entry. Shapes in "Facts for builders". One API response is split into one `assistant` line per content block, sharing `message.id`. Every `tool_use.id` has exactly one `user` line with the `tool_result` (49/49). No duplicate `uuid` after resume or compaction; only metadata lines repeat. `/clear` starts a new session id and a new file; resume and `/compact` keep the id and append to the same file. A 204819-byte `cat` result is offloaded to `<session>/tool-results/<id>.txt`. TodoWrite was not available in this build.
Decision: default kept; the ported schemas take the arms listed in "Facts for builders"; "load full result" can use `toolUseResult.persistedOutputPath`.
Tasks changed: none (the shapes feed A6, H1, H2, H3, H4)

Row 20: PASS
Evidence: `docs/spike/dialog-keys.md` (every dialog verified by the hook that followed and the screen).
Observed: `send-keys -l` reaches the TUI for every dialog. In numbered menus a digit selects and confirms; Enter confirms the highlighted first row. A digit on a text row only focuses it; text then `\r` submits. Multi-select: a digit or Enter toggles, then a Submit row and a review screen (`1. Submit answers`). Elicitation forms need arrows, Space and Enter on Accept. Bash dialogs show 4 options in all three variants, Edit/Write and MCP 3, ExitPlanMode 3. `permission_suggestions` predicts the KIND of option 2 (`addRules` -> "don't ask again for: <prefix> *" or "... commands in <cwd>"; `addDirectories` -> "always allow access to <dir> from this project"; `setMode` only -> "switch to accept edits"), not its exact text (`ruleContent` is the exact command, the label shows `perl *`). AskUserQuestion and ExitPlanMode carry no `permission_suggestions`. No or Esc fires no hook. "Don't ask again" writes `.claude/settings.local.json` at the git root. Prompt submit: text and `\r` as two sends submit at 0 ms (about 30 ms real), 100 ms and 500 ms; `line one\nline two` + `\r` is ONE `UserPromptSubmit`. A dim (SGR 2) ghost suggestion in the input box is not input.
Decision: default kept. A10's `ENTER_GAP_SECONDS` is not needed (0 works; 0.1 is harmless). "Allow always" is offered for Bash, Edit/Write and MCP (option 2 is always present there), with its label read from the screen or worded by kind; ExitPlanMode, AskUserQuestion and elicitation have none. Multi-select and elicitation forms have a clear multi-step mapping (dialog-keys.md); C7/G3/P4 may still send them to "Answer in the panel".
Tasks changed: C7, G3, P4 (key bytes and labels from dialog-keys.md, verbatim)

Row 21: pending
Evidence: -
Observed: the owner's iPhone Access test (SP5) has not run.
Decision: -
Tasks changed: decided before W5 (P1, P5)

Row 22: PASS (tmux stays)
Evidence: two `claude --bg` sessions, `claude agents`, `logs`, `attach`, about 6 minutes of the 30.
Observed:
1. Live output is only a one-shot `claude logs <id>` dump of raw TUI bytes, or an interactive `claude attach <id>` that itself needs a terminal; the per-session socket protocol is undocumented.
2. Typing works only through an attach client in a terminal; `--bg` ignores `--session-id` ("warning: --bg manages the session id; ignoring --session-id"), and prints only an 8-hex prefix (full id from `claude agents --json` `sessionId` or the `SessionStart` hook).
3. Sessions are daemon-pre-spawned spares: per-call env (`WM_*`) does not reach their hooks, and idle sessions are stopped by the daemon after about an hour.
Decision: tmux stays (default).
Tasks changed: none

Row 23: PASS (dialog shows, no hook before it)
Evidence: one session started with a prompt in a folder Claude Code had never seen, in the launchd-started server.
Observed: at 14 s and 32 s the screen shows the folder-trust dialog: "Accessing workspace: <folder>", "Quick safety check: Is this a project you created or one you trust? ...", options `❯ No, exit` (highlighted by default) and `Yes, I trust this folder`, footer "Enter to confirm · Esc to cancel". No hook fired before it (42 s, all lanes' spool searched). Accept bytes (via `send-keys -l`): `\x1b[B` then `\r`; `SessionStart` `source` `startup` 0.15 s after the `\r`, then the prompt ran (`UserPromptSubmit`, reply, `Stop`). Accepting writes `projects["<folder>"].hasTrustDialogAccepted = true` into `~/.claude.json`.
Decision: default kept ("dialog and no hook before it": A5's 20 s startup check spools `wm.startup_timeout`); the "dialog after a hook" branch does not apply.
Tasks changed: none

## Fixture index

Hook payloads, `agent/tests/fixtures/hooks/` (the `payload` as the hook received it; cwd `/work/project`, home `/home/owner`):
- `01-SessionStart-startup.json` - startup start, with `model`
- `02-UserPromptSubmit.json` - typed prompt, `prompt` field
- `03-Stop-bg-empty.json` - `Stop` with `background_tasks: []`, `session_crons`, `last_assistant_message`
- `04-PreToolUse-Bash-sandboxed.json` - curl in the sandboxed folder (no PermissionRequest follows)
- `05-Notification-permission_prompt-sandbox-network.json` - "A sandboxed command needs network access"
- `06-PreToolUse-Bash.json` - main-thread Bash, `tool_use_id`
- `07-PermissionRequest-Bash.json` - no `tool_use_id`, `permission_suggestions` addDirectories
- `08-PreToolUse-mcp__probe__echo_text.json` - MCP tool, `mcp_server {name, source}`
- `09-PermissionRequest-mcp__probe__echo_text.json` - MCP permission, suggestion addRules localSettings
- `10-PreToolUse-AskUserQuestion.json` - `questions` input
- `11-PermissionRequest-AskUserQuestion.json` - PermissionRequest fires for AskUserQuestion (row 12)
- `12-PreToolUse-Write.json` - Write in a plan session (`permission_mode` plan)
- `13-PostToolUse-Write.json` - Write result (plan file write)
- `14-PreToolUse-ToolSearch.json` - internal ToolSearch before a deferred tool
- `15-PostToolUse-ToolSearch.json` - its result
- `16-PreToolUse-ExitPlanMode.json` - `plan` + `planFilePath`
- `17-PermissionRequest-ExitPlanMode.json` - same input as PreToolUse
- `18-Notification-permission_prompt.json` - "Claude needs your permission" (detached pane)
- `19-Notification-permission_prompt-plan.json` - "Claude Code needs your approval for the plan"
- `20-PostToolUse-mcp__probe__echo_text.json` - MCP result, identical input
- `21-PostToolUse-Bash.json` - Bash result, identical input
- `22-PostToolUse-ExitPlanMode-unedited.json` - `tool_input` `{}`
- `23-SubagentStop-internal.json` - empty `agent_type`, never started (follows Stop)
- `24-PermissionRequest-Write.json` - Write permission in a plan session
- `25-Notification-idle_prompt.json` - 60 s after Stop
- `26-PreToolUse-Read.json` - Read
- `27-PostToolUse-Read.json` - Read result
- `28-PreToolUse-Edit.json` - Edit input
- `29-PermissionRequest-Edit.json` - Edit permission
- `30-PreToolUse-mcp__probe__ask_choice.json` - the broken probe tool
- `31-PermissionRequest-mcp__probe__ask_choice.json` - its permission
- `32-PostToolUse-Edit.json` - Edit result, identical input
- `33-PostToolUseFailure-mcp__probe__ask_choice.json` - MCP server error, `error`, `is_interrupt`
- `34-PreToolUse-mcp__probe__ask_flag.json` - elicitation tool
- `35-PermissionRequest-mcp__probe__ask_flag.json` - its permission
- `36-Elicitation-probe.json` - boolean schema, no `elicitation_id`
- `37-Notification-elicitation_dialog.json` - "Claude Code needs your input"
- `38-ElicitationResult-probe.json` - `action` accept, `content`
- `39-Notification-elicitation_response.json` - the result notification
- `40-PostToolUse-mcp__probe__ask_flag.json` - tool result after elicitation
- `41-SessionEnd-clear.json` - `reason` clear
- `42-SessionStart-clear.json` - `source` clear, no `model`
- `43-PreToolUse-Agent.json` - Agent input (no `run_in_background`)
- `44-PostToolUse-Agent.json` - `isAsync: true`, `status: async_launched`, `outputFile`
- `45-SubagentStart-general-purpose.json` - `agent_id` + `agent_type`
- `46-Stop-bg-running.json` - the `background_tasks` entry shape
- `47-PreToolUse-Bash-subagent.json` - `agent_id` + `agent_type` in a subagent (row 16)
- `48-PostToolUse-Bash-subagent.json` - the subagent's result
- `49-PreToolUse-mcp__probe1__ask_choice.json` - enum elicitation tool
- `50-PermissionRequest-mcp__probe1__ask_choice.json` - its permission
- `51-SubagentStop-general-purpose.json` - `agent_transcript_path`, `background_tasks`
- `52-UserPromptSubmit-task-notification.json` - injected `<task-notification>` prompt
- `53-Elicitation-probe1.json` - enum schema
- `54-PostToolUse-AskUserQuestion.json` - adds `answers`, `annotations`
- `55-ElicitationResult-probe1.json` - `content {color: green}`
- `56-PostToolUse-mcp__probe1__ask_choice.json` - its result
- `57-PostToolUseFailure-Bash.json` - `exit 3`, `error` "Exit code 3"
- `58-PermissionRequest-Bash-subagent.json` - `agent_id` + `agent_type`, identical input to PostToolUse
- `59-SessionEnd-prompt_input_exit.json` - `/exit`
- `60-PostToolUse-ExitPlanMode-edited.json` - edited plan text, no `planFilePath`

Transcripts, `agent/tests/fixtures/transcripts/` (scrubbed: memory and CLAUDE.md text is `neutral memory text`; the local tool, agent, skill and MCP listings and the system prompt copies keep their keys with at most 3 list items and `neutral environment text` for long strings; account and org UUIDs zeroed; `gitBranch` `main`; JSON written ASCII-escaped):
- `full-session.jsonl` - plain chat, Bash, Read, Edit, a background subagent, a 200 KB offloaded result, thinking blocks, `/compact`, a resume, `ai-title`
- `full-session/subagents/agent-aa07fe221f11cd0c4.jsonl` - the subagent's own transcript (`isSidechain` true, `agentId`)
- `full-session/subagents/agent-aa07fe221f11cd0c4.meta.json` - subagent meta (`toolUseId`, `agentType`, `requestShape`)
- `full-session/tool-results/bdmfa1wik.txt` - the offloaded result (first 4 KB of 204819 bytes)
- `after-clear.jsonl` - the new file `/clear` starts (new session id)
- `dialogs-bash-mcp.jsonl` - Bash and MCP permission answers (accept, don't ask again, reject)
- `dialogs-ask-edit.jsonl` - AskUserQuestion single-select and free text, Edit answers
- `dialogs-ask-multi.jsonl` - AskUserQuestion multi-select
- `dialogs-plan.jsonl` - ExitPlanMode accept, manual, feedback, Esc
- `dialogs-elicit-edit.jsonl` - elicitation accept/decline/cancel, Edit accept-edits

The same transcripts for the chat renderer, `panel/web/src/chat/__fixtures__/`:
- `spike-full-session.jsonl` - as `full-session.jsonl`
- `spike-full-session-subagent.jsonl` - as `full-session/subagents/agent-aa07fe221f11cd0c4.jsonl`
- `spike-after-clear.jsonl` - as `after-clear.jsonl`
- `spike-dialogs-bash-mcp.jsonl` - as `dialogs-bash-mcp.jsonl`
- `spike-dialogs-ask-edit.jsonl` - as `dialogs-ask-edit.jsonl`
- `spike-dialogs-ask-multi.jsonl` - as `dialogs-ask-multi.jsonl`
- `spike-dialogs-plan.jsonl` - as `dialogs-plan.jsonl`
- `spike-dialogs-elicit-edit.jsonl` - as `dialogs-elicit-edit.jsonl`

## Facts for builders

Hook fields, per event (every payload also has `session_id`, `cwd`, `transcript_path`, `hook_event_name`, `scratchpad_dir`; all but some `SessionStart` have `prompt_id`):
- `SessionStart`: `source`; `model` on `startup` and `compact`; on `resume` and `fork` instead `context_tokens`, `estimated_cache_write_usd`, `prompt_cache_likely_expired`, `seconds_since_last_response`; `prompt_id` only on `compact`; `clear` has none of these.
- `UserPromptSubmit`: `permission_mode`, `prompt`.
- `PreToolUse`: `effort` `{level}`, `permission_mode`, `tool_input`, `tool_name`, `tool_use_id`; `mcp_server` `{name, source}` for MCP tools; `agent_id`, `agent_type` inside a subagent.
- `PermissionRequest`: `effort`, `permission_mode`, `permission_suggestions` (absent for AskUserQuestion and ExitPlanMode), `tool_input`, `tool_name`; `mcp_server`; `agent_id`, `agent_type` in a subagent. No `tool_use_id`.
- `PermissionDenied`: `effort`, `permission_mode`, `reason`, `tool_input`, `tool_name`, `tool_use_id` (auto-mode classifier denials only).
- `PostToolUse`: `duration_ms`, `effort`, `permission_mode`, `tool_input`, `tool_name`, `tool_response`, `tool_use_id`; `mcp_server`; `agent_id`, `agent_type`.
- `PostToolUseFailure`: `duration_ms`, `effort`, `error`, `is_interrupt`, `permission_mode`, `tool_input`, `tool_name`, `tool_use_id`; `mcp_server`.
- `Notification`: `message`, `notification_type`.
- `Stop`: `background_tasks`, `effort`, `last_assistant_message`, `permission_mode`, `session_crons`, `stop_hook_active`.
- `SubagentStart`: `agent_id`, `agent_type`.
- `SubagentStop`: `agent_id`, `agent_transcript_path`, `agent_type`, `background_tasks`, `effort`, `last_assistant_message`, `permission_mode`, `session_crons`, `stop_hook_active`.
- `Elicitation`: `mcp_server_name`, `message`, `mode`, `requested_schema`.
- `ElicitationResult`: `action`, `content`, `mcp_server_name`, `mode`.
- `SessionEnd`: `reason`.
- `StopFailure`: not observed.

Values seen: `source` `startup`, `clear`, `resume`, `fork`, `compact`. `reason` `clear`, `prompt_input_exit`, `other`. `ElicitationResult.action` `accept`, `decline`, `cancel`; `mode` `form`. `PostToolUseFailure.error` for Bash `exit 3`: `Exit code 3`.

Notification `notification_type` values: `permission_prompt` ("Claude needs your permission" for tool dialogs and AskUserQuestion; "Claude Code needs your approval for the plan" for ExitPlanMode; "A sandboxed command needs network access"), `idle_prompt` ("Claude is waiting for your input", 60 s after `Stop`), `elicitation_dialog` ("Claude Code needs your input"), `elicitation_response` ("Elicitation response for server \"<name>\": <action>"). `permission_prompt` and `elicitation_dialog` arrive about 6 s after the request.

`background_tasks` entry (on `Stop` and `SubagentStop`, a list, `[]` when none): `{"id": "<17 hex>", "type": "subagent", "status": "running", "description": "<text>", "agent_type": "general-purpose"}`.

History continuation (row 11): `cd <cwd from the transcript> && claude "<msg>" --resume <id>` (keeps `<id>`, `source` `resume`; no `--session-id`). A new id: `claude "<msg>" --resume <id> --fork-session --session-id <uuid>` (`source` `fork`). `--resume <id> --session-id <uuid>` without `--fork-session` exits 1: `Error: --session-id with --continue or --resume also needs --fork-session.`

Permission modes: the CLI accepts `--permission-mode` `acceptEdits`, `auto`, `bypassPermissions`, `manual`, `dontAsk`, `plan` (no `default`). Payload `permission_mode` values: `default` (for the CLI's `manual`), `plan`, `acceptEdits`, `auto`, `bypassPermissions`; `dontAsk` not observed. Bypass also needs `--allow-dangerously-skip-permissions`.

Folder trust (row 23): options `No, exit` (default) and `Yes, I trust this folder`; accept with `\x1b[B` then `\r`; no hook before it.

Transcript shapes (row 19):
- `assistant` lines: one content block each (`text`, `tool_use`, `thinking`), sharing `message.id` within one response; carry `apiBlockIndex`, `requestId`. Thinking: `{type: "thinking", thinking: "", signature}` with entry `thinkingDisplay: "updates"`, `thinkingDurationMs`.
- `user` lines: string content (prompts, meta) or blocks `tool_result`, `text`. A `tool_result` line has `toolUseResult` (structured result), `sourceToolAssistantUUID` (the `tool_use` line's `uuid`), and the answer: `permissionDecision {decision: accept|reject, source: user_temporary|user_permanent|user_reject|config, grantScope: once|session, reasonCode/reasonType}`, `toolDenialKind: "user-rejected"|"automode-blocked"`, `toolDenialBeforeRun`, `userFeedback`.
- `isMeta` user lines: `<system-reminder>...` and `<local-command-caveat>...`.
- `system` subtypes: `stop_hook_summary`, `turn_duration`, `compact_boundary`, `local_command` (`commandRun: {command: "clear"}`), `informational` (`level` `warning`, the account-switch thinking warning).
- `attachment.type`: `hook_success`, `hook_additional_context`, `environment`, `model`, `deferred_tools_delta`, `deferred_tools_record`, `agent_listing_delta`, `mcp_instructions_delta`, `skill_listing`, `instructions`, `session_context`, `date`, `credential_org`, `remote_session_change`, `prompt_snapshot`, `file`, `compact_file_reference`, `plan_mode`, `plan_mode_exit`, `plan_mode_reentry`, `edited_text_file`.
- `ai-title`: `{type, aiTitle, sessionId}`, rewritten after every turn. `last-prompt`: `{type, lastPrompt (cut with an ellipsis after about 200 chars), leafUuid, sessionId}`; the first line of a file is a `last-prompt` with `leafUuid` only; `leafUuid` appears only there.
- Subagent: `<session>/subagents/agent-<agentId>.jsonl` + `agent-<agentId>.meta.json` (`agentType`, `isBuiltIn`, `launchedWithDefaults`, `description`, `toolUseId`, `spawnDepth`, `requestShape`, `requestNonInteractive`, `model`, `pickedEffortModel`, `finished`); subagent lines have `isSidechain` true, `agentId`, the parent `sessionId`, first `parentUuid` null. Completion returns as a `queue-operation` enqueue/dequeue pair plus a `<task-notification>` user prompt.
- Offload: `tool_result.content` = `<persisted-output>\nOutput too large (200KB). Full output saved to: <abs path>/<session>/tool-results/<id>.txt\n\nPreview (first 2KB):\n...\n</persisted-output>`; `toolUseResult` has `persistedOutputPath`, `persistedOutputSize`, truncated `stdout`.
- `/compact`: same session id and file; `SessionStart` `source` `compact`; `system` `compact_boundary` `{parentUuid: null, logicalParentUuid, compactMetadata: {trigger, preTokens, postTokens, ...}}`, then a `user` line with `isCompactSummary` and `isVisibleInTranscriptOnly` true.
- `/clear`: new session id, new file; the old file stays.

cswap `list --json` on 0.29.0 (observed): an object `{schemaVersion: int, activeAccountNumber: int, accounts: [...], unclaimedCredentials: [str]}`. Account keys: `number`, `email`, `organizationName`, `organizationUuid`, `isOrganization`, `active`, `usageStatus` (`ok`, `relogin_required`), `usage` (`null` when `relogin_required`), `usageFetchedAt`, `usageAgeSeconds`, `loginExpiresAt` (ISO), `lastGoodUsage`, `lastGoodFetchedAt`, `lastGoodAgeSeconds`. `usage`: `fiveHour {pct}`, `sevenDay {pct, resetsAt, countdown, clock, expectedPct, aheadOfPace, projectedExhaustionAt, willLastToReset}`, `scoped[]` (the same plus `name`). No `alias` key. `organizationName` can hold the email (PII). `list --json` takes 0.10-0.12 s and prints no update notice; `cswap status` prints an update notice first. A running auto-switch was not observed; no cswap subcommand reports one. From the installed source: `pgrep -fl 'cswap auto'` misses the engine when the menubar app hosts it (`menubar_settings.json` `auto_switch_enabled`).
cswap 1.1.0: the object `{accounts, activeAccountNumber, schemaVersion}` is from plan 3's Old-system table, not observed here.
