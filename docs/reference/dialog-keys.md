# Dialog keys

An em-dash the TUI draws is written `\u2014` in this file (the repo allows only `-`).

Measured against claude 2.1.329 (`--model sonnet`, `--permission-mode manual`; plan dialogs: `--permission-mode plan`) in 200x50 tmux 3.7c panes.
Every byte below is sent as literal text with `tmux send-keys -t =<session>: -l -- <text>` (a trailing `;` as `-H 3b`). No tmux key names are used for dialog answers.

General rules:
- In every numbered permission / plan / single-select menu, a **digit selects and confirms at once** (no Enter needed). Enter confirms the highlighted row, and the first row is highlighted when the menu opens.
- An Esc on a permission dialog behaves like "No". **No hook fires for No or Esc** (no PostToolUse, no PermissionDenied, no Stop). The screen shows `Did not run 1 call` / `Interrupted · What should Claude do instead?` (Bash, MCP) or `Rejected update to <file>` / `Rejected write to <file>` (Edit, Write). The transcript `user` entry with the `tool_result` carries `toolDenialKind: "user-rejected"`, `toolDenialBeforeRun: true` and `is_error: true`. `PermissionDenied` fired only for an auto-mode classifier denial (`reason: "[Destructive or Unwanted Actions]"`; transcript `toolDenialKind: "automode-blocked"`).
- Every accepted answer is recorded in the transcript as `permissionDecision` on the tool_result's `user` entry: `{decision:"accept", source:"user_temporary", grantScope:"once"|"session"}` or `{source:"user_permanent"}` for a "don't ask again" choice; a rejection with feedback is `{decision:"reject", source:"user_reject"}` plus `userFeedback`.
- "Don't ask again" (`destination: "localSettings"`) writes `.claude/settings.local.json` **at the git root**, not at the cwd.

## Permission dialogs

| dialog | tool | option labels (verbatim) | choice | bytes | Enter confirms default? | verified (hook seen) |
|---|---|---|---|---|---|---|
| Bash, file-touching (`touch alpha.txt`) | Bash | `1. Yes` / `2. Yes, and always allow access to /work/project from this project` / `3. Yes, and switch to auto mode · auto mode handles these prompts for you` / `4. No`; footer `Esc to cancel · Tab to amend`; header `Bash command`, line `Tip: auto mode handles these prompts for you \u2014 choose "switch to auto mode" below` | Yes | `1` | yes: `\r` = Yes | PostToolUse Bash |
| | | | Always allow dir | `2` | | PostToolUse Bash (piped variant); grant `session`, no file written |
| | | | No | `4` | | none fires; screen "Did not run 1 call"; transcript `user-rejected` |
| | | | Esc | `\x1b` | | the same as No |
| | | payload `permission_suggestions`: `[{type:addDirectories, directories:[<cwd>], destination:session}, {type:setMode, mode:acceptEdits, destination:session}]` | | | | |
| Bash, unlisted program (`perl -e 'print 4'`, `ruby -e 'puts 4'`) | Bash | `1. Yes` / `2. Yes, and don’t ask again for: perl *` (typographic apostrophe) / `3. Yes, and switch to auto mode · auto mode handles these prompts for you` / `4. No`; extra line `This command requires approval` | Don't ask again | `\x1b[B` then `\r` (two sends) | | PostToolUse Bash; rule `Bash(perl *)` written to `<git root>/.claude/settings.local.json` |
| | | | Switch to auto mode | `3` | | PostToolUse Bash; status bar then `⏵⏵ auto mode on` |
| | | payload: `[{type:addRules, rules:[{toolName:Bash, ruleContent:"perl -e 'print 4'"}], behavior:allow, destination:localSettings}]` (the exact command, while the label shows a prefix `perl *`) | | | | |
| Bash, piped + redirected (`ls \| wc -l > n.txt`) | Bash | the same 4 labels as the file-touching variant (`2. Yes, and always allow access to <cwd> from this project`) | Always allow dir | `2` | | PostToolUse Bash |
| | | payload: `[{type:addDirectories, …, destination:session}]` only (no setMode entry, yet the dialog still shows 4 options) | | | | |
| Edit (`edit-me.txt`) | Edit | header `Edit file`, diff, `Do you want to make this edit to edit-me.txt?` / `1. Yes` / `2. Yes, and switch to accept edits (auto-approve file edits and common file commands) for this session (shift+tab)` / `3. No`; footer `Esc to cancel · Tab to amend` | Yes | `1` | yes: `\r` = Yes | PostToolUse Edit |
| | | | Accept edits | `2` | | PostToolUse Edit; status bar `⏵⏵ accept edits on` |
| | | | No | `3` | | none fires; "Rejected update to edit-me.txt"; transcript `user-rejected` |
| | | payload: `[{type:setMode, mode:acceptEdits, destination:session}]` | | | | |
| Write (after plan approval) | Write | `Create file` / `Do you want to create plan-out.txt?` / same 3 options as Edit | Esc | `\x1b` | | none fires; "Rejected write to plan-out.txt" |
| MCP tool (`probe` `echo_text`) | mcp__probe__echo_text | header `Tool use`, `probe \u2014 Echo Text Tool: (MCP)`, `text: "hi"`, `Do you want to proceed?` / `1. Yes` / `2. Yes, and don't ask again for probe \u2014 Echo Text commands in /work/project` / `3. No`; footer `Esc to cancel · Tab to amend` | Yes | `\r` | yes | PostToolUse |
| | | | Don't ask again | `2` | | PostToolUse; rule `mcp__probe__echo_text` written to `<git root>/.claude/settings.local.json` |
| | | | No | `\x1b[B`, `\x1b[B`, `\r` (three sends) | | none fires; "Did not run 1 call" |
| | | payload: `[{type:addRules, rules:[{toolName:"mcp__probe__echo_text"}], behavior:allow, destination:localSettings}]` | | | | |
| ExitPlanMode | ExitPlanMode | `Ready to code?` / `Here is Claude's plan:` … `Claude has written up a plan and is ready to execute. Would you like to proceed?` / `1. Yes, and use auto mode` / `2. Yes, manually approve edits` / `3. Tell Claude what to change` with sub-line `shift+tab to approve with this feedback`; footer `ctrl+g to edit in Vim · ~/.claude/plans/<slug>.md` | Yes + auto mode | `\r` | yes: Enter = option 1, the mode becomes auto | PostToolUse ExitPlanMode |
| | | | Yes, manual | `2` | | PostToolUse ExitPlanMode; the mode becomes manual |
| | | | Feedback | `3` (moves the cursor into the text row and does not submit), then the text, then `\r` (separate sends) | | no hook for the rejection itself; transcript `permissionDecision.reject` + `userFeedback:"use the word fine instead"`; the model then calls ExitPlanMode again (new PreToolUse + PermissionRequest) |
| | | | Esc | `\x1b` | | none fires; transcript `user-rejected`; still in plan mode |
| | | payload: no `permission_suggestions`; `tool_input` = `{plan, planFilePath}`; Notification `permission_prompt` "Claude Code needs your approval for the plan" | | | | |

## AskUserQuestion

PreToolUse **and PermissionRequest** fire for AskUserQuestion (`tool_input.questions[]`, no `permission_suggestions`).

| dialog | tool | option labels (verbatim) | choice | bytes | Enter confirms default? | verified (hook seen) |
|---|---|---|---|---|---|---|
| single-select, 3 options | AskUserQuestion | header `☐ Fruit`, `Which fruit?`, `1. Apple` (description line `Apple` under it), `2. Banana`, `3. Cherry`, `4. Type something.`, divider, `5. Chat about this`; footer `Enter to select · ↑/↓ to navigate · Esc to cancel` | Banana | `2` (selects and submits) | yes: `\r` = option 1 (`Tea`) | PostToolUse `answers: {"Which fruit?":"Banana"}` |
| | | | Esc | `\x1b` | | none fires; screen "Declined to answer Claude's questions"; transcript `user-rejected` |
| | | | Chat about this | `5` | | no PostToolUse; Stop; transcript `reject` + `userFeedback:"The user wants to clarify these questions…"` |
| free text ("Type something.") | AskUserQuestion | row 4 `4. Type something.`; once on it the footer adds `ctrl+g to edit in Vim` and the row echoes the typed text (`❯ 4. purple dots`) | free text | `4` (moves the cursor to the text row, does NOT submit), then `purple dots`, then `\r` (separate sends) | | PostToolUse `answers: {"Which color?":"purple dots"}` |
| multi-select, 3 options | AskUserQuestion | tab bar `←  ☐ Pets  ✔ Submit  →`, `1. [ ] Cat` … `3. [ ] Fish`, `4. [ ] Type something`, an unnumbered `Submit` row, `5. Chat about this`; checked rows show `[✔]`, the tab shows `☒` | Cat + Fish | `1`, `3` (each digit toggles, the cursor stays on row 1), then `\x1b[B` x4 to `Submit`, `\r` -> review screen `Review your answers` / `● Which pets?` / `→ Cat, Fish` / `1. Submit answers` / `2. Cancel`, then `1` | no: `\r` on a row toggles it | PostToolUse `answers: {"Which pets?":"Cat, Fish"}` |
| | | | to the review screen directly | `\x1b[C` (right arrow, while the cursor is not in a text row) | | review screen |
| | | | free text in multi | arrow down to row 4 (`\x1b[B` x3), type `Hammer` (the row becomes `[✔] Hammer`), `\x1b[B` to `Submit`, `\r`, then `1` | | PostToolUse `answers: {"Which tools?":"Saw, Hammer"}`. Typing while the cursor is on another row (after `4`) was dropped; `\x1b[C` inside the text row moves the text cursor and does not switch tabs |

### Several questions

Measured against claude 2.1.337 (`--model haiku`), 200x50 pane, each key one `tmux send-keys -l` with no gap between keys. One tab per question, then `✔ Submit`: tab bar `←  ☐ Fruit  ☐ Pets  ✔ Submit  →`, an answered tab shows `☒`. A single-select tab's digit selects and moves to the next tab. A multi-select tab that is not the last one draws `Next` where the last one draws `Submit`. After the last tab the review screen `Review your answers` lists each question with `→ <answer>` above `1. Submit answers` / `2. Cancel`.

| dialog | tool | option labels (verbatim) | choice | bytes | Enter confirms default? | verified (hook seen) |
|---|---|---|---|---|---|---|
| single `Which fruit?` (Apple, Banana, Cherry), then multi `Which pets?` (Cat, Dog, Fish) | AskUserQuestion | tab 1 as a single-select menu, tab 2 as a multi-select one with `Submit` | Banana; Cat + Fish, by right arrow | `2` (moves to the Pets tab), `1`, `3`, `\x1b[C` (to the review screen), `1` | no | answers `{"Which fruit?":"Banana","Which pets?":"Cat, Fish"}` |
| multi `Which tools?` (Saw, Drill, File), then single `Which color?` (Red, Green, Blue) | AskUserQuestion | tab 1 multi-select with `Next` under `4. [ ] Type something`, tab 2 a single-select menu | Saw + free text; free text | `1`, `\x1b[B`, `\x1b[B`, `\x1b[B`, `Hammer`, `\x1b[B` (to `Next`), `\r` (moves to the Color tab), `4`, `purple dots`, `\r` (to the review screen), `1` | no | answers `{"Which tools?":"Saw, Hammer","Which color?":"purple dots"}` |
| single `Which fruit?` (Apple, Banana), then single `Which drink?` (Tea, Coffee) | AskUserQuestion | two single-select tabs | Banana; Tea | `2`, `1` (to the review screen), `1` | no | answers `{"Which fruit?":"Banana","Which drink?":"Tea"}` |

## Elicitation (MCP form mode)

An MCP tool whose form field is a `Literal` is rejected under `mcp<2` ("Elicitation schema field 'color' must be a primitive type"); the field is declared as `color: str` with `json_schema_extra={"enum": [...]}` instead. The tool permission dialog comes first (`1. Yes` / `2. Yes, and don't ask again for probe \u2014 Ask Choice commands in …` / `3. No`); it is answered `1` before the form opens.

| dialog | tool | option labels (verbatim) | choice | bytes | Enter confirms default? | verified (hook seen) |
|---|---|---|---|---|---|---|
| enum (`ask_choice`) | mcp__probe__ask_choice | `MCP server “probe” requests your input` / `Pick a color` / `❯ * Color: ▸ not set` / `Accept    Decline`; footer `Esc to cancel · ↑/↓ to navigate · Backspace to unset · → to expand`; expanded: `Color: ▾`, `◯ red` / `◯ green` / `◯ blue`, footer `… Space to select`; after selection `✔ Color: ▸ green` | green, accept | `\x1b[C` (expand), `\x1b[B` (to green), ` ` (select + collapse), `\x1b[B` (to Accept), `\r` | no: `\r` on the field moves to Accept; `\r` on Accept with the field unset shows `⚠ Color` / `This field is required` and stays open | ElicitationResult `{action:"accept", content:{color:"green"}, mode:"form"}`, Notification `elicitation_response`, PostToolUse |
| | | | decline | `\x1b[B` (from the field to Accept), `\x1b[C` (to Decline: `Accept  ❯ Decline`), `\r` | | ElicitationResult `{action:"decline"}` |
| | | | cancel | `\x1b` closes an expanded list; a second `\x1b` cancels the form | | ElicitationResult `{action:"cancel"}` |
| boolean (`ask_flag`) | mcp__probe__ask_flag | `Confirm?` / `❯ * Confirm: ☐` / `Accept    Decline`; footer `… Space to toggle`; checked `✔ Confirm: ☒` | true | ` ` (toggle), `\x1b[B`, `\r` | no: an untouched `☐` counts as unset; `\r` then `\r` gives `This field is required` | ElicitationResult `{action:"accept", content:{confirm:true}}` |
| | | | false | ` `, ` ` (toggle on, then off: `✔ Confirm: ☐`), `\x1b[B`, `\r` | | ElicitationResult `{action:"accept", content:{confirm:false}}` |

The Elicitation hook payload: `{mcp_server_name, message, mode:"form", requested_schema:{type:object, properties:{color:{type:string, title, enum:[...]}}, required:[...]}}`.

## Prompt submit timing

`hello there` and `\r` as two separate `tmux send-keys` calls (each call is a separate tmux process, so "0 ms" still has about 30 ms between the two keystrokes).

| text | gap requested | measured (first send + gap) | submitted (UserPromptSubmit) | newline left in the input box |
|---|---|---|---|---|
| `hello there` | 0 ms | about 30 ms | yes, 5 of 5 runs | no |
| `hello there` | 100 ms | about 135 ms | yes | no |
| `hello there` | 500 ms | about 530 ms | yes | no |
| `line one\nline two` | 0 ms | about 30 ms | yes, ONE event with `prompt:"line one\nline two"` (the `\n` is a newline in the box, not a submit) | no |
| `line one\nline two` | 100 ms | about 135 ms | yes, one event | no |
| `line one\nline two` | 500 ms | about 530 ms | yes, one event | no |

Ghost text: after a turn the input box can show a dim suggestion (`\x1b[2m…` in `capture-pane -e`, for example `hello there`, `Write it to a file`, `! echo fine > p2.txt`). That text is not input: it was not submitted, and typed text replaces it. A screen reader of the input box must ignore dim text.
