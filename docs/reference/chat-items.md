# Chat items

The panel's chat renders one format for every agent and every kind of session. The agent on the Mac makes it, live from the agent's protocol and from the agent's own history, and the browser keeps it in an item store keyed by item id. The browser knows nothing of any agent's own format. The code is `agent/wm_agent/chat_items.py` and `panel/web/src/chat/items.ts`; a test keeps their constants equal.

## Updates

A chat frame carries a list of updates. An update is `{op, id, ...fields}`:

| `op` | Carries | Does |
|---|---|---|
| `started` | `kind` and the item's fields | Makes the item, or merges the fields into the item that has this `id`; an item that already ended (`done`, `error` or `cancelled`) keeps its status, so a `started` sent again in a replay does not make it run again |
| `delta` | `text` only | Appends `text` to the item's `text` |
| `completed` | the fields that changed | Merges the fields into the item that has this `id`, and makes it when it is new (then it names `kind`) |

A field set to null clears it: the item no longer has it. The fields a kind always has fall back to their defaults instead: `text`, and a tool's `name` and `title`, to an empty string, `todos` to an empty list, and `tool_kind` and `notice_kind` to `other`. An update that changes nothing is no change: the browser keeps the item's object, so a row that did not change does not draw again. The browser takes an update of an unknown item that names no `kind`, and a `delta` of an unknown item, as nothing. It also ignores a field of an update that is not a field of the stored item's kind or one of the common fields, so a `completed` update without a `kind` cannot give an item a field of another kind. Of the items of one kind without a parent, the browser's `newestTop` is the one made last or whose content changed last (its `text`, `todos`, or a tool's `input` and `detail`), not the one a patch of `status`, `ended_at` or `output` touched; the todo bar shows the todos of `newestTop('todo')`, so a subagent's own list is not the session's.

`chat_items.check` refuses an update that is not well formed, and every adapter's tests run its updates through it. It refuses an unknown `op`, `kind`, `tool_kind`, `status` or `notice_kind`, a field the item's kind does not have, a time that is not ISO 8601, a `delta` with anything but `text`, or a text over the limit.

## Fields

Every item may carry:

| Field | Value |
|---|---|
| `id` | The item's id, a string |
| `kind` | `user`, `message`, `thinking`, `tool`, `plan`, `todo`, `subagent` or `notice` |
| `turn` | The id of the prompt that opened the turn, or null |
| `parent` | The id of the `subagent` item it belongs to, or null. An item with a parent is drawn inside it, and the chat's top level lists only items without one |
| `status` | `running`, `done`, `error` or `cancelled` |
| `started_at`, `ended_at` | ISO 8601 times |

Each kind adds its own fields:

| Kind | Fields |
|---|---|
| `user` | `text`, `truncated`, `images` (`[{mime}]`, never the data), `fork_at` (an opaque string that a fork from this prompt takes, or null) |
| `message` | `text`, `truncated` |
| `thinking` | `text`, `truncated` |
| `tool` | `name` (the agent's own tool name), `tool_kind`, `title`, `input` (as the agent gave it), `detail`, `output`, `request_id`, `truncated` (`input` or `detail` was cut; `output` has its own flag) |
| `plan` | `text`, `truncated`, `request_id` |
| `todo` | `todos`: `[{text, status, active}]`, `status` being `pending`, `in_progress` or `completed` and `active` the text to show while it runs, or null |
| `subagent` | `agent_type`, `title`, `output` |
| `notice` | `notice_kind` (`divider`, `summary`, `attachment`, `error` or `other`), `text`, `truncated` |

A tool's `tool_kind` is `read`, `edit`, `command`, `search`, `fetch`, `mcp` or `other`. Its `detail` is what the panel draws for that kind, and its absence means the panel draws the `input`:

| `tool_kind` | `detail` |
|---|---|
| `command` | `{command}` |
| `edit` | `{path, changes: [{old, new}]}`, or `{path, diff}` where `diff` is unified diff text, for agents that give one |
| `read` | `{path}` |
| `search` | `{pattern, path}` |
| `fetch` | `{url}` or `{query}` |
| `mcp` | `{server, tool}` |
| `other` | none |

A tool's or subagent's `output` is `{text, truncated, is_error}`, or null while it runs. A `request_id` is the id of the approval the agent waits for on that tool or plan; it is set when the agent asks and cleared when the request is answered or cancelled or the turn ends. The browser finds the item of a request by it, and the approval card shows that item's details.

## Facts

A frame may carry `facts` beside its items: the session's `title`, `model` and `context_tokens`. A key the agent does not know is null or absent.

## Limits

- A text field is at most 32768 Unicode code points (`TEXT_MAX_CHARS`, counted in code points on both sides). Longer text is cut, never inside a surrogate pair, and the item is marked `truncated`.
- Each string inside a tool's `input` and inside its `detail` (for example `changes[].old` and `changes[].new`) is cut to the same limit, and the tool is marked `truncated`. An adapter may cut a tool's strings shorter, to keep each of its updates under 256 KiB.
- An adapter that streams `delta` updates stops sending once the item's text reaches the limit, and marks the item `truncated`.
- An image becomes `{mime}`. Its data never leaves the Mac.

## Ids

An id is a string the adapter makes. It is stable: the same event gets the same id whether the adapter sees it live or reads it again from the agent's history, so the browser, which merges by id, holds one item and not two. It is never reused within a session: two different things never share an id.

## In the browser

`panel/web/src/lib/chatStream.ts` takes each `chat` frame as it comes from the agent:

- **Updates.** A malformed update, one with an unknown `op`, no string `id`, or a `delta` without text, is dropped. The rest of its frame is still taken.
- **Facts.** A frame's `facts` merge shallowly into the facts held so far. A key set to null clears it.
- **`since`.** The last `since` a frame carried replaces the one held. The browser sends it back as it is in its next `chat-resume`.
- **`replay_done`.** It ends "Loading conversation", as a refused resume does.
- **Children.** The chat lists only items without a parent. A child shows inside its parent's run, so a child whose parent is missing is not shown.
- **Approvals.** The chat's live facts hold the items that carry a `request_id`, by request id. The approval card finds the item of its marker's `request_id` and shows, above its buttons, a command's `command`, an edit's diff, a plan's Markdown, or any other tool's `title`. With no item for the request, an `external` session or a chat that is not open, the card shows only the tool name, as the marker gives it.
- **Hidden items.** An `attachment` notice shows only in Debug, and an empty `thinking` item is no row, in the chat and in a run alike.

## Claude

`agent/wm_agent/adapters/claude_items.py` makes Claude's items. One converter reads a transcript entry and a `claude -p` stream-json line alike, since both carry `type`, `uuid`, `message.id` and `message.content` blocks. Its ids:

| Item | Id |
|---|---|
| A prompt, a notice | The entry's `uuid` |
| A text or thinking block | `<message.id>/<n>`, `n` counting that message's text and thinking blocks in order; Claude writes one block per line, each with the message's id |
| A tool, plan, todo or subagent item | The `tool_use` id |
| A subagent run whose file names no Task or Agent call | `run:<agent id>` |
| The list the Task tools build | `tasks:<conversation>` |

- A tool is `read` (Read), `edit` (Edit, MultiEdit, Write, NotebookEdit), `command` (Bash, BashOutput, KillShell), `search` (Grep, Glob, LS), `fetch` (WebFetch, WebSearch), `mcp` (`mcp__*`) or `other`. Task and Agent calls are `subagent` items, ExitPlanMode a `plan` item and TodoWrite a `todo` item. AskUserQuestion is an `other` tool titled by its first header.
- Each update of a tool has one budget of 16384 characters, so it stays under 256 KiB however its text is escaped: the title, `input` and `detail` of its start share it, and so do the `output` and the diff of its result, where the diff takes at most 14336 and the `output` the rest. An edit's content travels in `detail`, and its `input` keeps a 256-character preview of each content string. A cut marks the tool `truncated`, or its `output`. A subagent's `output` has the text limit of its own.
- A user entry of tool results completes those tools: `output` is the result text, `status` is `error` or `done`, `ended_at` the entry's time. A result Claude marked truncated stays marked. A Bash result shows its stdout, then its stderr under `stderr:`, and an interrupted run is `cancelled`. An edit result with Claude's `structuredPatch` replaces the item's `detail` with `{path, diff}`. A Task or Agent result ends with a line of its time, tokens and tool uses. A rejected plan with the owner's words gives an `other` notice after it, with those words.
- TaskCreate and TaskUpdate stay tools, and each successful result in a main file also gives the `todo` item `tasks:<conversation>` with the list so far; a subagent's Task calls leave it alone. That id needs the conversation: a converter made without one keys the list `tasks:` until it has one. A converter that does not see a conversation from its start is first given that file's Task calls and results before where it starts (`seed_lines`, from `transcript.task_lines`), so the list it sends is whole: the chat service's converter on a replay that starts inside a main file, and the live adapter's each time a conversation is named (at its start, for a resumed run or an adopted session, and when an `init` names another, for a fork), reading at most 4 MiB of the transcript. When they cannot all be read, the converter sends no list for that conversation (`tasks_partial`). A TaskCreate result for a task id the list holds adds nothing, so a line fed again does not double a task. A main file the tail reads again from its start, because it was written again shorter, has the converter forget its list and the uuids it saw first (`restart`), so it builds them again.
- The argv carries `--replay-user-messages`, so Claude writes each prompt back on stdout (`isReplay`) with a `uuid`, and the adapter's live prompt item takes that `uuid` as its id, as the transcript's line has it, so a prompt seen live and again in a replay is one item.
- A prompt carries `fork_at`, its uuid, when it is a prompt the owner sent in the current main file and not a subagent's. When the current main file changes (`/clear`), `set_conversation` clears `fork_at` on the prompts of the earlier one.
- `/clear` and `compact_boundary` give a `divider` notice, and so does a slash command's echo: its prompt as `/name args`, its output as the output text (none for empty output). A compaction summary gives a `summary` notice, an attachment an `attachment` notice labelled by its type (and its file or hook), an API error an `error` notice, and a turn's length an `other` notice. A content block of a kind not known here, and a `system` line of an unknown subtype that has `content`, give an `other` notice with the block's type or the cut content.
- A subagent file's lines carry `parent`: the id of the call its meta file names, also when that call was not fed (a file read before its call, a resume that starts after it), or `run:<agent id>` for a file that names no call. Live, a subagent's line names its call in `parent_tool_use_id`. A call not fed yet starts as a `subagent` item without a title, which the call fills in when it comes; a run is titled by its agent type.
- Every other entry type is listed in `IGNORED_TYPES` and dropped; a test fails on a type in the recorded fixtures that is neither mapped nor listed.
- A feed starts at a message's first line: the `n` of a text or thinking block counts from the first line of the message the converter saw. Two identical blocks in one message are one item. The converter forgets a message's blocks once the next message of the same chain (the main one, or one subagent's) starts, and remembers the last 16384 uuids to drop a line fed twice.
- Live, the Claude adapter (`agent/wm_agent/adapters/claude.py`) owns one converter per session and feeds it every `assistant` and `user` line of `claude -p` and its `system` `init` and `compact_boundary` lines. An `init` that names another session id makes it the conversation. A prompt Claude echoes (`isReplay`) belongs to the turn that runs and never opens one. A `can_use_tool` request Claude waits on sets `request_id` on the item of its `tool_use_id` when that is a tool or a plan; a Task, Agent or TodoWrite call gets none, and its approval card shows the tool's name; the request's answer, its cancel, a tool result for that call, the turn's end and Claude's exit clear it, and so does a request the bridge replays that was answered before. The facts sent are only those that changed since the last sent, so a live line never clears a fact the transcript gave (the title). The runtime hands the updates and facts to the chat service after it spooled the line's events, and gives a live `started` update without `started_at`, and a live `completed` one that sets a `status` without `ended_at`, its own clock, since stream lines carry no time. A line the bridge replays after a restart makes the same ids again, with no time, so the times they had stay. A line the converter fails on gives no items; its events go out as ever. The runtime keeps, per session, the open request patches it published (the latest `request_id` of each item, dropped once cleared) and its facts merged, and the chat service sends a viewer that attaches while the session runs that snapshot, as it stood when its `chat-attach` arrived, once, after the transcript lines it owes and before the live updates kept since, so the approval card of a request asked before the viewer came finds its item. Live lines carry no title: while the runtime runs the session, the chat service reads the transcript's `ai-title` and `custom-title` entries alone, so `facts.title` follows.
- Facts: `title` is the latest `custom-title`, else the latest `ai-title`. `model` and `context_tokens` come from the last main assistant message that is not `<synthetic>`; `init` gives only the model, and a `compact_boundary` resets `context_tokens`.

## Codex

`agent/wm_agent/adapters/codex_items.py` makes Codex's items. One converter reads the `item/*` notifications of `codex app-server` and the turns of a `thread/read` answer alike, since both carry Codex's thread items. Its ids:

| Item | Id |
|---|---|
| A thread item | Codex's item id, the same live and from `thread/read` |
| A turn's plan list (`turn/plan/updated`) | `plan:<turn id>` |
| A notice the adapter adds | `notice:<turn id>:<request id>`, the JSON-RPC id of the request it is about, so an adapter that takes over the process makes the same id |

- `turn` is the id of the turn's first `userMessage` item.
- `userMessage` is a `user` item (`images` from its image inputs), `agentMessage` a `message`, `reasoning` a `thinking` item (its summary, or its raw content when it has none; Codex often gives neither, and an empty `thinking` item is no row), `plan` a `plan` item (the plan Codex proposes in its `plan` collaboration mode, Mooring's `plan` mode; it carries no `request_id`, since Codex asks no approval of it), `contextCompaction` a `divider` notice and the review mode items `other` notices. `hookPrompt`, `functionCallOutput` and `sleep` give none.
- Tools: `commandExecution` is `command`, named `Shell`, with `detail {command}` and the aggregated output, `is_error` when it failed, was declined or exited non-zero; `fileChange` is `edit`, named `Edit`, with `detail {path, diff}`; `mcpToolCall` is `mcp` with `detail {server, tool}`, named `<server>.<tool>`; `webSearch` is `fetch` with `{query}` or, for an opened page, `{url}`; `imageView` is `read` with `{path}`; any other item is an `other` tool named by its tool or type. Codex's `inProgress`, `completed`, `failed` and `declined` are `running`, `done`, `error` and `cancelled`. A tool still running when its turn ends interrupted becomes `cancelled`, one when its turn fails `error`, since Codex may send no `item/completed` for it.
- A file change's diff is unified diff text: Codex gives an added or deleted file's content, which becomes one hunk of `+` or `-` lines, and an updated file's diff as it is. A change of several files puts `--- a/<path>` and `+++ b/<path>` before each, and `path` lists them. `item/fileChange/patchUpdated` replaces the detail.
- Live, `item/started` gives a `started` update and `item/completed` a `completed` one with every field and `kind`, so an item whose start was not seen is still made; `startedAtMs` and `completedAtMs` give `started_at` and `ended_at`. `item/agentMessage/delta`, `item/plan/delta` and the reasoning deltas append; a reasoning item streams its summary or its raw text, whichever comes first, and the completion's text replaces what was streamed. A command's output deltas are not streamed. A `thread/read` answer gives one `completed` update per item, without times; in a turn still running, an item whose status is `inProgress` gives a `started` update instead, and a running tool the adapter's read shows is ended with its turn as one seen live.
- Each tool update stays under 256 KiB: a command or path at most 4096 characters, the title 512, a diff 14336 and the output 16384, each cut marking the tool `truncated` or its `output`.
- The adapter sets `request_id` on the item an approval or a question names (`itemId`); the answer, `serverRequest/resolved`, the item's completion and the turn's end clear it. A request Mooring declines (`item/permissions/requestApproval`, `mcpServer/elicitation/request`) leaves an `other` notice: "Codex asked for more access; Mooring declined it".
- Facts: `title` is the thread's name (`thread/name/updated`), `model` the session's model, `context_tokens` the last call's `totalTokens` (`thread/tokenUsage/updated`).
- `history` on the adapter reads `thread/read` with turns through a fresh converter, leaving out the items of the turns the viewer has (`since` `{"turns": n}`); its updates, facts and count of ended turns come as a replay (`Outgoing.replay`, `replay_facts`, `replay_turns`), never as live updates. The runtime hands them to the chat service as they are, without its clock, and their facts only fill what the live facts leave unset. A thread no process runs is read the same way through a one-shot `codex app-server` in the session's home (`codex_history.read`).

## ACP

`agent/wm_agent/adapters/acp_items.py` makes the items of an ACP agent (Hermes, agy, OpenCode) from its `session/update` notifications, live and from a `session/load` replay alike. Its ids:

| Item | Id |
|---|---|
| Every item | `<token>:i<n>`, `n` counting the items the adapter's converter made, since ACP's chunks carry no id; `<token>` is the adapter's own, so an adapter that takes over the process (after an agent restart) never makes an id an earlier one made |
| A tool call | The id its `toolCallId` got at its first update in the turn; the same call id in a later turn makes a new item |
| A turn's plan | One id per turn, which each `plan` update replaces |

- A prompt the adapter sends is a `user` item, which opens a turn: the items after it carry its id as `turn`. A `user_message_chunk` opens one the same way when no turn runs; while one runs it is the agent's echo of the prompt and gives nothing.
- `agent_message_chunk` is a `message` item and `agent_thought_chunk` a `thinking` item. A chunk appends to the text item open when it is of the same kind and names the same `messageId` (or none); any other chunk, tool call or plan, and the turn's end, complete it. A user chunk's image adds to `images` (its mime type only), and each update sends the whole list.
- Tools: `tool_call` starts a tool item and `tool_call_update` merges what it names into it. ACP's tool kind is the item's `name`; its `tool_kind` is `command` for `execute`, `read`, `edit`, `search` and `fetch` as they are, and `other` for any other. `title` is the call's title, `input` its `rawInput`. ACP's `pending` and `in_progress` are `running`, `completed` and `failed` `done` and `error`; a call without a status runs. A tool still running when its turn ends interrupted becomes `cancelled`, one when its turn fails `error`.
- `detail` is `{path, diff}` from a `diff` content block, as unified diff text made from its `oldText` and `newText` (an absolute path named as it is, a relative one under `a/` and `b/`, a new file from `/dev/null`); `{command}` for an `execute` call, from its `rawInput`'s `command` (a list joined by spaces); `{path}` for `read`, `edit` and `search` from its first location.
- A tool's `output`, once it ends, is the text of its `content` blocks, else its `rawOutput` (as JSON when not a string); `is_error` when it failed.
- `plan` is the turn's `todo` item, its entries the list as it stands; a priority is dropped.
- Each tool update stays under 256 KiB: the title at most 512 characters, each string of `input`, a command or a path 4096, a diff 14336 and the output 16384, each cut marking the tool `truncated` or its `output`.
- `available_commands_update` gives the adapter's `commands` and no item; `current_mode_update` and `config_option_update` give none either. A kind not named here is dropped; a test fails on a kind in the fixtures that is neither handled nor listed in `IGNORED_UPDATES`.
- The adapter sets `request_id` (`<toolCallId>/<JSON-RPC id of the request>`) on the item of the tool call a `session/request_permission` names; the answer, an interrupt, the call's end and the turn's end clear it.
- Facts: `title` is the latest `session_info_update`'s, `model` the `currentValue` of the config option of category `model` (from the session's answer and each `config_option_update`), `context_tokens` the latest `usage_update`'s `used`.
- A resume uses `session/load` when the agent offers `loadSession` (else `session/resume`, which replays nothing). The load's replay gives no live items; the adapter keeps it as the conversation so far, and the history read sends it ([ACP history](protocol.md#acp-history)).

## History

For Claude and Codex the live stream and the history make the same items with the same ids. For an ACP agent a read from the running adapter returns that adapter's own items; a one-shot `session/load` makes ids of its own (`load:i<n>`), and its first frame carries `reset` when the viewer holds another stream's items. The agent reads the history from where the agent keeps it, when a viewer attaches, and never stores it:

| Agent | Read from | `since` |
|---|---|---|
| Claude | the conversation's transcript file, for `platform` and `external` sessions alike | `main:<conversation>` and `subagent:<id>` keys (the transcript files) to byte positions |
| Codex | `thread/read` with turns, from the running session's adapter or a one-shot `codex app-server` in the session's home | `{"turns": n}`, the turns that have ended |
| ACP agents | the items the running session's adapter made, or a one-shot `session/load` in the session's folder | `{"updates:<stream>": n}`, the updates the source made |

The browser keeps the last `since` a frame carried and sends it back in `chat-resume`; it never reads its content. The browser reads no agent's own format: the transcript schemas and the parsers live on the Mac, in the agent. The details of each read are in [Protocol](protocol.md#agent-socket).

## Transport

Items and facts travel only in `chat` frames over the agent socket, to the one viewer that attached. They are never stored, never logged and never sent to core or Telegram. A frame holds at most 256 KiB, and a larger item goes alone. See [Protocol](protocol.md#agent-socket).
