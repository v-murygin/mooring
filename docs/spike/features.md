# Spike: facts for the 0.4.0 feature wave

Date: 2026-11-21 (one MacBook). Versions: `claude` 2.1.330 (the 2026-11-20 spike ran 2.1.329), `tmux` 3.7c.
Setup: as `results.md` "Setup" - a tmux server `-L wm-spike` started by a LaunchAgent in `gui/<uid>` (server ppid 1, `XPC_SERVICE_NAME` in its global environment, `-f /dev/null`), every session in a 200x50 pane of it, in a neutral scratch git repo (written `/work/project` here; files `README.md`, `src/calc.py`, `docs/notes.md`), model sonnet unless a row says otherwise. Every session ran `claude --setting-sources project,local --strict-mcp-config --settings <file with skipDangerousModePermissionPrompt and skipAutoPermissionPrompt true> --model sonnet ...`, so no user-level hook, plugin or MCP server loaded (checked: no new external session in core, no spool line for the folder). A recorder hook for 12 events sat in the repo's committed `.claude/settings.json`. Screens are `capture-pane -p` (no ANSI); runs of spaces are shortened below.

Keys were sent as `agent/wm_agent/terminal.py` sends them: one `tmux send-keys -t =<s>: -l -- <text>` and then `send-keys -l -- "\r"`, no gap. Shift+Tab is the literal `\x1b[Z` via `send-keys -l`.

## Rows

### S1: PASS - footer text per mode and the Shift+Tab cycle

Sent: sessions started with `--permission-mode` `manual`, `acceptEdits`, `plan`, `auto` (each once without and once with `--allow-dangerously-skip-permissions`), `bypassPermissions` (with the flag), `dontAsk`, and `manual` on `--model haiku`; then `\x1b[Z` up to 10 times, the footer read 0.3 s or 0.6 s after each press.

Observed: the footer is the LAST non-blank line of the screen. Its left part per mode (idle):
- manual: `⏸ manual mode on · ? for shortcuts`
- acceptEdits: `⏵⏵ accept edits on (shift+tab to cycle)`
- plan: `⏸ plan mode on (shift+tab to cycle)`
- auto: `⏵⏵ auto mode on (shift+tab to cycle)`
- bypassPermissions: `⏵⏵ bypass permissions on (shift+tab to cycle)`
- dontAsk: `⏵⏵ don't ask on (shift+tab to cycle)`

During a turn the hint after `·` changes (`⏸ manual mode on · esc to interrupt`, `⏵⏵ accept edits on (shift+tab to cycle) · esc to interrupt`); the mode words stay. The same line can also carry, after the mode, `· ← for agents`, `· /tasks to see subagents`, `· ctrl+t to hide tasks`, and on the right `◐ medium · /effort` or the hint `tmux focus-events off · add 'set -g focus-events on' to ~/.tmux.conf and reattach for focus tracking`.

Cycle (identical for every start mode, for sonnet and haiku, idle or during a turn):
- without `--allow-dangerously-skip-permissions`: manual -> acceptEdits -> plan -> auto -> manual (4 modes; bypass never appears)
- with it (and every bypass start): manual -> acceptEdits -> plan -> bypassPermissions -> auto -> manual (5 modes)
- a `dontAsk` start leaves on the first press to manual and never comes back (4-cycle as above).

0.3 s after a press the footer already shows the new mode; three presses sent back to back moved three steps.

Decision: the footer table (F7 `modeswitch.py`), matched as a substring of the last non-blank line:

| mode | substring |
|---|---|
| manual | `manual mode on` |
| acceptEdits | `accept edits on` |
| plan | `plan mode on` |
| auto | `auto mode on` |
| bypassPermissions | `bypass permissions on` |
| dontAsk | `don't ask on` |

Cycle order for the menu (F11): `CYCLE = [manual, acceptEdits, plan, auto]`, and `[manual, acceptEdits, plan, bypassPermissions, auto]` for a session started with bypass (only a bypass start adds the flag). `dontAsk` is never reachable by Shift+Tab. The spec's 0.3 s wait and 6-press bound hold (worst distance 4 presses).

### S2: FAIL - `/model` switches but saves the Mac's default; `/effort` not typed

Sent: `/model haiku` then `\r` in a sonnet session with two finished turns; then `1`; then a prompt.

Observed: typing `/model haiku` closes the `/` menu at the space (screen `❯ /model haiku`). After `\r` a confirm dialog:

```
  Switch model?
  Your next response will be slower and use more tokens
  This conversation is cached for the current model. Switching to Haiku 5.5 means the full history gets re-read.
  ❯ 1. Yes, switch to Haiku 5.5
    2. No, go back
  Enter to confirm · Esc to cancel
```

No hook fired for the dialog. `1` answered it: screen `⎿  Set model to Haiku 5.5 and saved as your default for new sessions`; transcript: three `user` entries (`<local-command-caveat>...`, `<command-name>/model</command-name> ... <command-args>haiku</command-args>`, `<local-command-stdout>Set model to \`Haiku 5.5\` and saved as your default for new sessions</local-command-stdout>`). The next turn wrote an `attachment` of type `model` (`identity.modelId` `claude-haiku-5-5`) and its `assistant` entry has `message.model` `claude-haiku-5-5`. AND the CLI wrote `"model": "haiku"` into the user settings file (`~/.claude/settings.json`), although the session was started with `--setting-sources project,local`: every new session on that Mac without `--model` now starts on that model.

Effort: the footer shows `◐ medium · /effort`, so `/effort <level>` exists. It was NOT typed: the CLI's own strings for it read "Set effort level to ... (saved as your default for new sessions)", with "(this session only)" only for levels that cannot be saved, so it would write the same file. Effort is readable without typing anything: `assistant` entries carry top-level `effort` and `perTurnEffort` (`medium`); hooks carry `effort {level}`.

Decision: no model chip and no effort chip in 0.4.0 (spec P2's "if it fails" column). F11 builds only the mode chip; F7 builds no model path. Parked for the backlog (label later): "switch a live session's model without changing the Mac's default model" (a resume with `--model` is one way).

### S3: PASS - typed `/command args` and `@path` submit as typed

Sent, each as one `send-keys -l` and then `\r`, in a manual session:
1. `/review x`
2. `Look at @src/calc.py and reply with the single word: seen` (`@path ` mid-text)
3. `Reply with the single word ok, then name the file @README.md` (`@path` at the end), and also `Say ok about @docs/notes.md`

Observed: one `UserPromptSubmit` per message with `prompt` byte-equal to the typed text (`'/review x'`, `'Look at @src/calc.py and reply with the single word: seen'`, `'Reply with the single word ok, then name the file @README.md'`, `'Say ok about @docs/notes.md'`); the input box was empty after each (`❯ ` or a dim ghost suggestion, which is not input). For 2 and 3 the screen shows `⎿  Read src/calc.py (2 lines)` / `Read README.md (1 line)` / `Read docs/notes.md (1 line)` (the `@` file is attached). For 1 the screen shows `❯ /code-review x` (`/review` is an alias of the built-in `/code-review`), which ran as a background agent (`Running in the background as @code-review`, a `<task-notification>` prompt when done).

Decision: `PASTE_MESSAGES = False` - the agent keeps typing messages with `send-keys -l` + `\r`; no bracketed paste (F7's `test_message_frame_typed_as_paste_when_configured` is not built). The composer still appends a space after a partial `@` token (P4).

### S4: PASS - `--add-dir` on start and resume; Read of an image there asks nothing

Sent: `--add-dir /work/extra` (a folder outside the repo holding an 8x8 PNG) on starts in `manual`, `acceptEdits`, `auto`; the prompt `Use the Read tool on /work/extra/red.png and reply with its main colour in one word.`; then `claude "<same prompt> again ..." --resume <id> --permission-mode manual --add-dir /work/extra` after `/exit`. Control: a manual start without `--add-dir`.

Observed: with `--add-dir`, every mode and the resume: `PreToolUse` Read, no `PermissionRequest`, `PostToolUse` Read, screen `Read 1 file (ctrl+o to expand)` then `⏺ Red.`. The resume kept the id. Control (no `--add-dir`):

```
 Read file
 Read(/work/extra/red.png)
 Do you want to proceed?
 ❯ 1. Yes
   2. Yes, allow reading from /work/extra during this session
   3. No
 Esc to cancel · Tab to amend
```

Side observation (auto start only): after the turn's `Stop` the TUI drew a dialog with no hook and no Notification: `Teach auto mode about your environment?` / `Auto mode works better when it knows your environment. Takes about a minute.` / `❯ 1. Yes` `2. Not now` `3. Don't show again` / `Enter to confirm · Esc to cancel` (not answered; session killed). The spike ran without the user settings file, which may already hold the answer on a real Mac.

Superseded by S4b (0.4.1): the row ran with the attachments folder under a trusted folder, so it never met the trust dialog.

Decision: `--add-dir <state>/attachments/cs-<id>` goes on every start, resume and fork argv (F5 as specced); no `<cwd>/.claude/wm-attachments/` fallback. Concern for F7 (parked, label bug): a dialog that no hook announces (the auto-mode one above) is not a spool marker, so `guard: "prompt"` cannot see it; a typed message's `\r` would answer it.

### S5: PASS - fork keeps the new id; works while the source runs

Sent (cwd = the source's cwd, source session alive and idle in another pane):
`claude "Reply with the single word: forked" --resume <src> --fork-session --session-id <new> -n "fork test" --model sonnet --effort medium --permission-mode manual --add-dir /work/extra` (plus the spike's isolation flags after them).

Observed: `SessionStart` `session_id` `<new>`, `source` `fork`, `transcript_path` `<project dir>/<new>.jsonl`; the new file holds the copied history (48 entries with `sessionId` `<new>`, none with `<src>`), `custom-title` and `agent-name` `fork test`; the rule above the prompt shows `fork test`. The source file did not change during the fork; the source answered a prompt right after (`⏺ original`), still under `<src>`.

Decision: F5's fork argv, in this order: `claude [prompt] --resume <fork_from> --fork-session --session-id <new uuid> [-n <title>] --model <m> --effort <e> --permission-mode <mode> --add-dir <dir>`. No "conversation is running" check for a fork.

### S6: PASS (behind an env) - todo tools are the Task tools

Sent: `Make a todo list with your todo tool, exactly three items: Read the notes, Write a short summary, Check the summary. Then mark the first item completed and the second in progress, and stop there. ...` - once plain, once with `CLAUDE_CODE_ENABLE_TODO_TOOLS=1` in the pane's environment.

Observed: plain (sonnet 5.5): no todo tool at all - neither `TodoWrite` nor `TaskCreate` is loaded or deferred; the model answered "I don't have a todo tool in this session". The CLI enables them for older models or with `CLAUDE_CODE_ENABLE_TODO_TOOLS=1` (from its code: `... return s.CLAUDE_CODE_ENABLE_TODO_TOOLS===!0`). With the env: `ToolSearch` `select:TaskCreate,TaskUpdate` (deferred tools), then:
- `TaskCreate` input `{subject, description, activeForm}`; `tool_result` content `Task #1 created successfully: Read the notes`; `toolUseResult` `{task: {id: "1", subject, description}}`. Ids are `"1"`, `"2"`, `"3"` in creation order.
- `TaskUpdate` input `{taskId: "1", status: "completed"}`; `toolUseResult` `{success: true, taskId, updatedFields: ["status"], statusChange: {from: "pending", to: "completed"}}`; statuses seen `pending`, `in_progress`, `completed`.
- TUI under the reply: `1/3 tasks done · 1 in progress`, `✔ Read the notes`, `◼ Write a short summary`, `◻ Check the summary`. The CLI also keeps `~/.claude/tasks/<session id>/<n>.json`.

Fixture: `panel/web/src/chat/__fixtures__/spike-todos.jsonl` (that session's main file, 72 lines, scrubbed as `results.md` "Fixture index" says: `/work/project`, `/home/owner`, `neutral memory text` / `neutral environment text`, account and org UUIDs zeroed, lists in hidden entries cut to 3 items, ASCII-escaped).

Decision: F11's extractor rebuilds the list from `TaskCreate` (id from `toolUseResult.task.id`, label `subject`, `activeForm`) and `TaskUpdate` (`taskId`, `status`); `TodoWrite` stays as the second arm (same CLI, older models). On this Mac's default models the bar stays hidden unless sessions get `CLAUDE_CODE_ENABLE_TODO_TOOLS=1`; whether the launcher sets it is the owner's call (parked, label idea).

### S7: FAIL - Shift+Tab writes no transcript entry; the next prompt carries the mode

Sent: in an idle session with one finished turn, one `\x1b[Z` (manual -> acceptEdits); the file read at +1 s and +10 s; then a prompt.

Observed: no new line after the press (file size and mtime unchanged at +10 s). The next prompt's `user` entry has `permissionMode` `acceptEdits` (as does `UserPromptSubmit.permission_mode`). The `permission-mode` entries (`{type: "permission-mode", permissionMode}`) are metadata the CLI re-appends with `mode`, `session-owner`, `atis-latch` at its flush points (after a turn's first request, at a turn's end, at exit), not on a change: a press DURING a turn shows up in the block written at that turn's end (a session pressed manual -> acceptEdits -> plan mid-turn ended its file with `permission-mode` `plan`); a press while idle shows up only with the next prompt.

Decision: as the "if it fails" column - the chip shows the acked mode until a newer `permission-mode` entry or `user.permissionMode` arrives (F11 derive reads both; `default` -> `manual`).

### S8: PASS - every allowlisted model reports a 1M window

Sent: `/context` in fresh sessions started with `--model opus`, `fable`, `sonnet`, `haiku`.

Observed (`/context` header): `Opus 5.5` `claude-opus-5-5` `31.1k/1m tokens (3%)`; `Fable 5.2` `claude-fable-5-2` `32.4k/1m tokens (3%)`; `Sonnet 5.5` `claude-sonnet-5-5` `31k/1m tokens (3%)`; `Haiku 5.5` `claude-haiku-5-5` `31.7k/1m tokens (3%)` (account on a Max plan). The transcript's model id has no `[1m]` suffix.

Decision: F11's `contextWindow` table: `claude-opus-5-5`, `claude-fable-5-2`, `claude-sonnet-5-5`, `claude-haiku-5-5` -> 1,000,000; a `[1m]` suffix -> 1,000,000; any other id -> 200,000 (default kept).

### S9: PASS - a session in `<repo>/.claude/worktrees/cs-x`

Sent: `git -C <repo> worktree add -b wm/cs-x <repo>/.claude/worktrees/cs-x HEAD`, `/.claude/worktrees/` appended to `<git common dir>/info/exclude`; a session started with cwd the worktree; a prompt; `/exit`; `claude "Reply with the single word: again" --resume <id>` from the worktree; `/exit`; an untracked file added and `git worktree remove <path>`; the file removed and `git worktree remove <path>` again.

Observed:
- No folder-trust dialog (the repo folder was trusted; the worktree under it inherits it). The repo's committed `.claude/settings.json` hooks ran in the worktree.
- Transcript project dir: the worktree's own, `~/.claude/projects/-work-project--claude-worktrees-cs-x/<id>.jsonl` (every `/` and `.` of the cwd becomes `-`), not the repo's.
- `--resume <id>` from the worktree: `SessionStart` `source` `resume`, same id, same file.
- Main tree `git status --short` empty with the exclude line (`git check-ignore -v`: `.git/info/exclude:7:/.claude/worktrees/`); worktree status empty after both sessions (Claude Code wrote nothing into it).
- `git worktree remove` with an untracked file: rc 128, `fatal: '<path>' contains modified or untracked files, use --force to delete it`. Clean: rc 0, folder gone, `git worktree list` shows only the main tree, branch `wm/cs-x` kept. The transcript dir stays after removal.

Decision: default kept (P14 as specced, F5). The "has changes" check for D3 can use `git -C <path> status --porcelain` (empty) and `git rev-list --count <base>..wm/cs-<id>` (0); the refusal text above is what "Failed: <git's message>" shows.

### S4b (0.4.1, 2026-11-22): `--add-dir` outside a trusted folder opens a trust dialog; `--settings` additionalDirectories asks nothing

Why: the 0.4.0 drill (F25 FAIL-1) met this on every start, resume, fork and scheduled run, with `--add-dir ~/.local/state/workflow-murygin/attachments/cs-<id>`:

```
 Adding a new directory:
 <the folder>
 This session hasn't worked here before. Is this a directory you created or one you trust?
 Claude Code'll be able to read, edit, and execute files here. Its skills, commands, and agents load and can run commands, and so can the git settings of its repository. Your answer holds for this
 session. Starting Claude Code in this directory and trusting it there lasts, and covers its whole repository or everything below it.
 Security guide
 ❯ No, exit
   Yes, add it
 Enter to confirm · Esc to cancel
```

Esc ends claude with status 1: `To go on without it, start again with the same flags but without --add-dir <the folder>. Add --resume to pick up an earlier conversation.`

Setup: `claude` 2.1.330, one MacBook, a private tmux socket, a scratch git repo with one commit under `~/Development/scratch`, every session `--setting-sources project,local --strict-mcp-config`, model haiku, an 8x8 PNG in the folder, the prompt `Use the Read tool on <folder>/red.png and reply with its main colour in one word.`

Cause: the CLI asks for an `--add-dir` folder (startup check `foldersToTrustForFlag`) unless that folder is trusted itself or through a parent in `~/.claude.json` `projects`, or lies inside the session's cwd. `~/Development` was trusted on the spike Mac, so `--add-dir` folders under it (this run's first five, and very likely F0's S4) never asked; `~/.local/state/...` has no trusted parent. The answer is not stored, and each session has its own folder, so it asks every time.

Observed:

| run | folder / flag | dialog | Read |
|---|---|---|---|
| `--add-dir` (manual, auto, with `-n` and `--session-id`, a dot folder, `tui: fullscreen`) | under a trusted parent | none | unasked |
| `--add-dir` | in a temp folder, no trusted parent | the dialog above | - |
| (ii) `--settings '{"permissions":{"additionalDirectories":["<folder>"]}}'`, no `--add-dir`: start (manual), resume (`--resume <id>`), fork (`--resume <id> --fork-session --session-id <new> -n ...`, auto) | same untrusted folder | none | unasked (`Read 1 file`, then `Red`) |
| control: neither flag, manual | same folder | none | asks (`Read file ... Do you want to proceed? 1. Yes 2. No`) |
| (i) the file in `<cwd>/.claude/wm-attachments/cs-<id>/`, no flag | inside the cwd | none | unasked; `git status --short` shows `?? .claude/` until excluded |
| (ii) with a `.claude/settings.local.json` holding `permissions.allow ["Bash(touch probe.txt)"]` | untrusted folder | none | the touch ran unasked: the flag's `permissions` merges with another source's, it does not replace it |
| two `--settings` (`A` then `B`) | untrusted folder | none | only the LAST one applies: the grant first and another `--settings` after it asked again |
| the argv the 0.4.1 code builds (`start_argv` with the grant) | untrusted folder | none | unasked |

(iii) `claude --help` lists no other flag that adds a readable folder. The CLI skips the check when `CLAUDE_CODE_SANDBOXED` is set, but that is undocumented and changes more than this; not used.

Decision (0.4.1): option (ii). Every start, resume and fork passes `--settings '{"permissions":{"additionalDirectories":["<state>/attachments/cs-<id>"]}}'` instead of `--add-dir`; the folder, its modes, the size caps and the sweep stay as they were, and so does the path the upload returns. Not (i): it would write the owner's uploads into every project folder (and into a non-git folder in plain sight), a sweep could not reach the folders of sessions the agent no longer knows, and each repo would need an exclude line. A `wm run` session whose owner typed `--settings` gets no grant (two `--settings` keep only the last): its first Read of an attachment asks. Drill line: start, resume, fork and a scheduled run reach the prompt with no dialog.

## Facts for builders (summary)

- `FOOTERS`: the S1 table; read the last non-blank line of `terminal.visible_text`.
- `CYCLE`: `[manual, acceptEdits, plan, auto]`; with `--allow-dangerously-skip-permissions`: `[manual, acceptEdits, plan, bypassPermissions, auto]`; `dontAsk` is start-only.
- Model / effort commands: `/model <alias>` works but asks to confirm mid-conversation and saves the Mac's default; `/effort` saves too - no chips (S2).
- `PASTE_MESSAGES = False` (S3).
- The attachments folder is granted by `--settings '{"permissions":{"additionalDirectories":[...]}}'` on start, resume and fork argv, never `--add-dir` (S4b; S4 is superseded).
- Fork argv: `claude [prompt] --resume <src> --fork-session --session-id <new> [-n <title>] --model ... --effort ... --permission-mode ... --settings <grant>` (S5, S4b).
- Todos: `TaskCreate` / `TaskUpdate` shapes (S6), fixture `spike-todos.jsonl`; off by default on 5.x models.
- Mode timing: no entry on Shift+Tab; `user.permissionMode` on the next prompt, `permission-mode` at the next flush (S7).
- Context windows: 1M for all four allowlisted models (S8).
- Worktrees: own transcript dir, resume works from the worktree, `git worktree remove` refuses a dirty tree without `--force`, branch kept (S9).

## Not left behind

The tmux server, the LaunchAgent, the scratch folder (repo and worktree), the spike sessions' folders under `~/.claude/projects`, `~/.claude/tasks`, `~/.claude/session-env`, `~/.claude/file-history` and the CLI's temp folder for the scratch path were removed after the run. Not removed, because live sessions write those files: the scratch folder's entry in `~/.claude.json` (`projects`) and the spike prompts in `~/.claude/history.jsonl`.
