// Adapted from d-kimuson/claude-code-viewer@9367cf006be9965c954e6cd36526f2195dce67ea src/web/app/projects/[projectId]/sessions/[sessionId]/components/conversationList/conversationRows.ts (MIT)
//
// Turns the chat stream's raw transcript lines into the items the chat view draws.
// The row keys and their de-duplication follow `getConversationKey` and
// `createUniqueRowKey` of the file above; the rest (dedupe, merge, pairing,
// subagent grouping) is this panel's own.
import {
  ConversationSchema,
  KnownConversationSchema,
  type AssistantEntry,
  type AttachmentEntry,
  type KnownConversation,
  type SystemEntry,
  type UserEntry,
} from './schema/index.ts'

/** Which transcript file a line came from: the session's main file (keyed by the
 *  Claude session id, the file's stem) or one subagent file. */
export type FileDescriptor =
  | { main: string }
  | { subagent: string; tool_use_id: string | null; agent_type: string | null }

export function fileKey(file: FileDescriptor): string {
  return 'main' in file ? `main:${file.main}` : `subagent:${file.subagent}`
}

/** One transcript line as the chat stream delivers it: its true byte offsets in
 *  its file (`end` includes the newline) and the line itself. */
export type ChatFrameEntry = { file: FileDescriptor; start: number; end: number; line: string }

/** A tool call. `result` is the paired result as `{ output, toolUseResult }`
 *  (the `tool_result` block and the entry's `toolUseResult`), null until it
 *  arrives. `startedAt` and `endedAt` are the `timestamp`s of the call's entry
 *  and of its result's, where the lines carry one. */
export type ToolCall = {
  id: string
  name: string
  summary: string
  input: unknown
  status: 'running' | 'done' | 'error'
  result: unknown | null
  truncated: boolean
  children: ConversationItem[]
  startedAt?: string
  endedAt?: string
}

export type AssistantBlock =
  | { type: 'text'; text: string }
  | { type: 'thinking'; text: string }
  | { type: 'tool'; call: ToolCall }
  | { type: 'unknown'; raw: unknown }

/** A prompt a fork can be cut after: the Claude session id of the main file it is in, and
 *  its line's `uuid`. Only the uuid goes to core. */
export type ForkPoint = { conversation: string; uuid: string }

export type ConversationItem =
  | { kind: 'user'; key: string; text: string; forkAt?: ForkPoint }
  | { kind: 'assistant'; key: string; blocks: AssistantBlock[] }
  | { kind: 'divider'; key: string; label: string }
  | { kind: 'summary'; key: string; text: string }
  | { kind: 'attachment'; key: string; label: string; raw: unknown }
  | { kind: 'subagents'; key: string; runs: SubagentRun[] }
  | { kind: 'raw'; key: string; reason: 'unknown' | 'hidden' | 'unparsed'; raw: unknown }

/** One subagent file whose Task/Agent call is not loaded: a run older than the
 *  replayed tail, or one for which the agent names no call. */
export type SubagentRun = { key: string; agentType: string | null; children: ConversationItem[] }

type Parsed =
  | { kind: 'known'; entry: KnownConversation; value: unknown }
  | { kind: 'unknown'; value: unknown }
  | { kind: 'unparsed'; value: unknown }

// The chat view rebuilds on every frame and keeps its entry objects, so each
// line is parsed once.
const parsedLines = new WeakMap<ChatFrameEntry, Parsed>()

function parse(entry: ChatFrameEntry): Parsed {
  const cached = parsedLines.get(entry)
  if (cached) return cached
  let parsed: Parsed
  let value: unknown
  try {
    value = JSON.parse(entry.line)
  } catch {
    value = undefined
  }
  if (value === undefined) {
    parsed = { kind: 'unparsed', value: entry.line }
  } else {
    const known = KnownConversationSchema.safeParse(value)
    if (known.success) parsed = { kind: 'known', entry: known.data, value }
    else if (ConversationSchema.safeParse(value).success) parsed = { kind: 'unknown', value }
    // Valid JSON that is no entry at all, such as the tailer's `{"unparsed": ...}`.
    else parsed = { kind: 'unparsed', value }
  }
  parsedLines.set(entry, parsed)
  return parsed
}

/** The line's JSON (cached with its parse), or undefined when it is not JSON:
 *  for readers of the same entries beside the conversation (`chat/derive.ts`),
 *  so no line is parsed twice. */
export function entryValue(entry: ChatFrameEntry): unknown {
  const parsed = parse(entry)
  return parsed.kind === 'unparsed' && typeof parsed.value === 'string' ? undefined : parsed.value
}

/** A `turn_duration` or a subagent's run time, as the cards print it. */
export function formatDuration(ms: number): string {
  if (ms < 1000) return `${ms}ms`
  // Rounded before it is split, so 59.96 s reads "1m 0s", never "60.0s" or "1m 60s".
  const tenths = Math.round(ms / 100)
  if (tenths < 600) return `${(tenths / 10).toFixed(1)}s`
  const seconds = Math.round(ms / 1000)
  return `${Math.floor(seconds / 60)}m ${seconds % 60}s`
}

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value)
}

function deepEqual(a: unknown, b: unknown): boolean {
  if (a === b) return true
  if (Array.isArray(a)) {
    return Array.isArray(b) && a.length === b.length && a.every((x, i) => deepEqual(x, b[i]))
  }
  if (isRecord(a) && isRecord(b)) {
    const keys = Object.keys(a)
    return keys.length === Object.keys(b).length
      && keys.every((k) => Object.hasOwn(b, k) && deepEqual(a[k], b[k]))
  }
  return false
}

// The argument a tool call is known by, shown beside its name.
const KEY_ARGUMENT: Record<string, string> = {
  Bash: 'command',
  Read: 'file_path',
  Edit: 'file_path',
  MultiEdit: 'file_path',
  Write: 'file_path',
  NotebookEdit: 'notebook_path',
  LS: 'path',
  Glob: 'pattern',
  Grep: 'pattern',
  Task: 'description',
  Agent: 'description',
  WebFetch: 'url',
  WebSearch: 'query',
  Skill: 'skill',
}

function keyArgument(name: string, input: unknown): string {
  if (!isRecord(input)) return ''
  const named = KEY_ARGUMENT[name]
  const value = named === undefined ? undefined : input[named]
  if (typeof value === 'string') return value
  if (name === 'TodoWrite' && Array.isArray(input.todos)) return `${input.todos.length} todos`
  return ''
}

type PairedResult = { output: Record<string, unknown>; toolUseResult: unknown; at: string | undefined }

type Group = { file: FileDescriptor; key: string; entries: ChatFrameEntry[] }

type Built = { group: Group; items: ConversationItem[]; calls: Map<string, ToolCall> }

export function buildConversation(
  entries: ChatFrameEntry[],
  opts: { debug: boolean },
): ConversationItem[] {
  const groups = groupByFile(entries)
  const kept = dedupe(groups)
  const results = pairResults(kept)
  const usedKeys = new Map<string, number>()
  const uniqueKey = (base: string): string => {
    const occurrence = usedKeys.get(base) ?? 0
    usedKeys.set(base, occurrence + 1)
    return occurrence === 0 ? base : `${base}_${occurrence}`
  }
  const built = groups.map((group) => buildGroup(group, kept, results, opts.debug, uniqueKey))
  return attachSubagents(built, uniqueKey)
}

/** One group per file, main files first (in the order they first appear), each
 *  sorted by `start`: replayed and live frames can arrive in any order. A
 *  subagent's descriptor is its latest one naming a `tool_use_id`: the first
 *  frames of a file can go out before its meta file names the call. */
function groupByFile(entries: ChatFrameEntry[]): Group[] {
  const byKey = new Map<string, Group>()
  for (const entry of entries) {
    const key = fileKey(entry.file)
    let group = byKey.get(key)
    if (!group) {
      group = { file: entry.file, key, entries: [] }
      byKey.set(key, group)
    } else if ('subagent' in entry.file && entry.file.tool_use_id !== null) {
      group.file = entry.file
    }
    group.entries.push(entry)
  }
  const groups = [...byKey.values()]
  for (const group of groups) group.entries.sort((a, b) => a.start - b.start)
  return [
    ...groups.filter((g) => 'main' in g.file),
    ...groups.filter((g) => !('main' in g.file)),
  ]
}

/** By `(file, start)` first, then by `uuid` (legacy `summary` by
 *  `summary:<leafUuid>:<summary>`): the same line replayed, or copied into
 *  another offset, appears once. */
function dedupe(groups: Group[]): Set<ChatFrameEntry> {
  const kept = new Set<ChatFrameEntry>()
  const positions = new Set<string>()
  const ids = new Set<string>()
  for (const group of groups) {
    for (const entry of group.entries) {
      const position = `${group.key}:${entry.start}`
      if (positions.has(position)) continue
      positions.add(position)
      const parsed = parse(entry)
      const id = parsed.kind === 'known' ? identity(parsed.entry) : null
      if (id !== null) {
        if (ids.has(id)) continue
        ids.add(id)
      }
      kept.add(entry)
    }
  }
  return kept
}

function identity(entry: KnownConversation): string | null {
  if (entry.type === 'summary') return `summary:${entry.leafUuid ?? ''}:${entry.summary}`
  const uuid = 'uuid' in entry ? entry.uuid : undefined
  return typeof uuid === 'string' ? `uuid:${uuid}` : null
}

/** Every `tool_result` by its `tool_use_id`, from any file: the result arrives
 *  in a later user entry than its call. */
function pairResults(kept: Set<ChatFrameEntry>): Map<string, PairedResult> {
  const results = new Map<string, PairedResult>()
  for (const entry of kept) {
    const parsed = parse(entry)
    if (parsed.kind !== 'known' || parsed.entry.type !== 'user') continue
    const content = parsed.entry.message.content
    if (typeof content === 'string') continue
    for (const block of content) {
      if (isRecord(block) && block.type === 'tool_result' && typeof block.tool_use_id === 'string') {
        results.set(block.tool_use_id, {
          output: block, toolUseResult: parsed.entry.toolUseResult, at: parsed.entry.timestamp,
        })
      }
    }
  }
  return results
}

function isTruncated(result: PairedResult): boolean {
  return result.output.truncated === true
    || (isRecord(result.toolUseResult) && result.toolUseResult.truncated === true)
}

function buildGroup(
  group: Group,
  kept: Set<ChatFrameEntry>,
  results: Map<string, PairedResult>,
  debug: boolean,
  uniqueKey: (base: string) => string,
): Built {
  const items: ConversationItem[] = []
  const calls = new Map<string, ToolCall>()
  // An API response is written one content block per line, all sharing
  // `message.id`; they merge into the item the first of them opened.
  const responses = new Map<string, { item: { blocks: AssistantBlock[] }; seen: unknown[] }>()

  const raw = (entry: ChatFrameEntry, reason: 'unknown' | 'hidden' | 'unparsed', value: unknown) => {
    if (reason === 'hidden' && !debug) return
    items.push({ kind: 'raw', key: uniqueKey(`raw:${group.key}:${entry.start}`), reason, raw: value })
  }

  const toolCall = (block: Record<string, unknown>, at: string | undefined): ToolCall => {
    const id = String(block.id)
    const name = String(block.name)
    const result = results.get(id)
    const call: ToolCall = {
      id,
      name,
      summary: keyArgument(name, block.input),
      input: block.input ?? {},
      status: result === undefined ? 'running' : result.output.is_error === true ? 'error' : 'done',
      result: result === undefined ? null : { output: result.output, toolUseResult: result.toolUseResult },
      truncated: result !== undefined && isTruncated(result),
      children: [],
      ...(at !== undefined && { startedAt: at }),
      ...(result?.at !== undefined && { endedAt: result.at }),
    }
    calls.set(id, call)
    return call
  }

  const assistant = (entry: ChatFrameEntry, e: AssistantEntry) => {
    const responseKey = e.message.id !== undefined ? `id:${e.message.id}` : `uuid:${e.uuid ?? entry.start}`
    let response = responses.get(responseKey)
    if (!response) {
      const item: ConversationItem = {
        kind: 'assistant',
        key: uniqueKey(`assistant:${group.key}:${e.message.id ?? e.uuid ?? entry.start}`),
        blocks: [],
      }
      items.push(item)
      response = { item, seen: [] }
      responses.set(responseKey, response)
    }
    for (const block of e.message.content) {
      if (response.seen.some((seen) => deepEqual(seen, block))) continue
      response.seen.push(block)
      if (block.type === 'text' && typeof block.text === 'string') {
        response.item.blocks.push({ type: 'text', text: block.text })
      } else if (block.type === 'thinking' && typeof block.thinking === 'string') {
        // An empty thinking block is a redacted one: nothing to show.
        if (block.thinking !== '') response.item.blocks.push({ type: 'thinking', text: block.thinking })
      } else if (block.type === 'tool_use' && typeof block.id === 'string' && typeof block.name === 'string') {
        response.item.blocks.push({ type: 'tool', call: toolCall(block, e.timestamp) })
      } else if (block.type === 'tool_result') {
        // A result belongs on its call's card.
      } else {
        response.item.blocks.push({ type: 'unknown', raw: block })
      }
    }
  }

  const user = (entry: ChatFrameEntry, e: UserEntry, value: unknown) => {
    if (e.isMeta === true) return raw(entry, 'hidden', value)
    const content = e.message.content
    const parts: string[] = []
    let unknownBlock = false
    let onlyResults = typeof content !== 'string' && content.length > 0
    for (const block of typeof content === 'string' ? [content] : content) {
      if (typeof block === 'string') parts.push(block)
      else if (block.type === 'tool_result') continue
      else if (block.type === 'text' && typeof block.text === 'string') parts.push(block.text)
      else if (block.type === 'image') parts.push('[image]')
      else if (block.type === 'document') parts.push('[document]')
      else unknownBlock = true
      onlyResults = false
    }
    // A user entry made only of tool results is no bubble: each result is on
    // its call's card.
    if (onlyResults) return
    const text = parts.join('\n')
    const id = e.uuid ?? `${group.key}:${entry.start}`
    if (e.isCompactSummary === true) {
      items.push({ kind: 'summary', key: uniqueKey(`summary:${id}`), text })
      return
    }
    const forkAt = 'main' in group.file ? forkPoint(group.file.main, e, value) : undefined
    if (text !== '') items.push({ kind: 'user', key: uniqueKey(`user:${id}`), text, ...(forkAt && { forkAt }) })
    if (unknownBlock) raw(entry, 'unknown', value)
  }

  const system = (entry: ChatFrameEntry, e: SystemEntry, value: unknown) => {
    if (e.isMeta === true) return raw(entry, 'hidden', value)
    const label = systemLabel(e)
    if (label === null) return raw(entry, 'hidden', value)
    items.push({ kind: 'divider', key: uniqueKey(`system:${e.uuid ?? `${group.key}:${entry.start}`}`), label })
  }

  const attachment = (entry: ChatFrameEntry, e: AttachmentEntry, value: unknown) => {
    items.push({
      kind: 'attachment',
      key: uniqueKey(`attachment:${e.uuid ?? `${group.key}:${entry.start}`}`),
      label: attachmentLabel(e),
      raw: value,
    })
  }

  for (const entry of group.entries) {
    if (!kept.has(entry)) continue
    const parsed = parse(entry)
    try {
      if (parsed.kind !== 'known') {
        raw(entry, parsed.kind, parsed.value)
        continue
      }
      const e = parsed.entry
      switch (e.type) {
        case 'user': user(entry, e, parsed.value); break
        case 'assistant': assistant(entry, e); break
        case 'system': system(entry, e, parsed.value); break
        case 'attachment': attachment(entry, e, parsed.value); break
        case 'summary':
          items.push({ kind: 'summary', key: uniqueKey(`summary:${e.leafUuid ?? ''}:${e.summary}`), text: e.summary })
          break
        default: raw(entry, 'hidden', parsed.value)
      }
    } catch {
      // A shape the loose schemas let through and this code did not expect.
      raw(entry, 'unknown', parsed.value)
    }
  }
  // A response whose only blocks were redacted thinking draws nothing.
  const visible = items.filter((item) => item.kind !== 'assistant' || item.blocks.length > 0)
  return { group, items: visible, calls }
}

/** A user line that starts this way is Claude Code's own text, not a prompt the owner sent. */
const NOT_TYPED = [
  '<task-notification>', '<local-command-stdout>', '<local-command-stderr>', '<bash-stdout>', '<bash-stderr>',
  '[Request interrupted by user',
]

/** Where a fork can be cut: a prompt the owner sent, in a main file, by its line's `uuid`.
 *  The rule is the agent's (`agent/wm_agent/forkcut.py`, `is_prompt`): not a subagent's
 *  line, not Claude Code's own text (meta, a compaction summary, a task notification, a
 *  command's output, an interruption), no tool result. */
function forkPoint(conversation: string, e: UserEntry, value: unknown): ForkPoint | undefined {
  if (typeof e.uuid !== 'string' || e.isSidechain === true || e.isMeta === true || e.isCompactSummary === true) return undefined
  const line = isRecord(value) ? value : {}
  if (line.promptSource === 'system' || (isRecord(line.origin) && line.origin.kind === 'task-notification')) return undefined
  const content: unknown = e.message.content
  let text = ''
  if (typeof content === 'string') {
    if (content.trim() === '') return undefined
    text = content
  } else if (Array.isArray(content) && content.length > 0) {
    const blocks = content.filter(isRecord)
    if (blocks.some((block) => block.type === 'tool_result')) return undefined
    const first = blocks.find((block) => block.type === 'text' && typeof block.text === 'string')
    if (first) text = String(first.text)
  } else {
    return undefined
  }
  const start = text.trimStart()
  return NOT_TYPED.some((prefix) => start.startsWith(prefix)) ? undefined : { conversation, uuid: e.uuid }
}

function systemLabel(e: SystemEntry): string | null {
  switch (e.subtype) {
    case 'turn_duration':
      return typeof e.durationMs === 'number' ? `Turn took ${formatDuration(e.durationMs)}` : 'Turn ended'
    case 'compact_boundary':
      return e.content ?? 'Conversation compacted'
    case 'local_command': {
      const command = e.commandRun?.command
      if (typeof command === 'string' && command !== '') return `/${command}`
      return stripTags(e.content ?? '') || 'Local command'
    }
    case 'informational':
      return `${e.level === 'warning' ? 'Warning: ' : ''}${e.content ?? ''}`
    case 'away_summary':
    case 'bridge_status':
      return e.content ?? null
    case 'api_error':
      return typeof e.retryAttempt === 'number' && typeof e.maxRetries === 'number'
        ? `API error, retry ${e.retryAttempt} of ${e.maxRetries}`
        : 'API error'
    case 'stop_hook_summary':
      return null
    default:
      return e.content
  }
}

function stripTags(text: string): string {
  return text.replace(/<[^>]*>/g, '').trim()
}

function attachmentLabel(e: AttachmentEntry): string {
  const a: Record<string, unknown> = e.attachment
  const path = a.displayPath ?? a.filename
  return typeof path === 'string' && path !== '' ? `${String(a.type)} ${path}` : String(a.type)
}

/** A subagent file's items become the children of the Task/Agent call whose id
 *  is the file's `tool_use_id` (for a teammate, the agent finds it by name). The
 *  files without that call loaded are one `subagents` item, first, never one row
 *  each at the end. */
function attachSubagents(built: Built[], uniqueKey: (base: string) => string): ConversationItem[] {
  const owner = new Map<string, Built>()
  for (const b of built) for (const id of b.calls.keys()) owner.set(id, b)
  const parentOf = new Map<Built, Built>()
  for (const b of built) {
    const file = b.group.file
    if ('main' in file || file.tool_use_id === null) continue
    const parent = owner.get(file.tool_use_id)
    if (!parent || parent === b) continue
    // Never a loop: a file cannot end up below itself.
    let up: Built | undefined = parent
    while (up && up !== b) up = parentOf.get(up)
    if (up === b) continue
    parentOf.set(b, parent)
  }
  const top: ConversationItem[] = []
  const orphans: SubagentRun[] = []
  for (const b of built) {
    const file = b.group.file
    const parent = parentOf.get(b)
    if ('main' in file) top.push(...b.items)
    else if (parent && file.tool_use_id !== null) parent.calls.get(file.tool_use_id)?.children.push(...b.items)
    else orphans.push({ key: uniqueKey(b.group.key), agentType: file.agent_type, children: b.items })
  }
  if (orphans.length === 0) return top
  return [{ kind: 'subagents', key: uniqueKey('subagents:unlinked'), runs: orphans }, ...top]
}

/** The session's title from its main files: the latest `custom-title`, else the
 *  latest `ai-title`, else null. */
export function conversationTitle(entries: ChatFrameEntry[]): string | null {
  let custom: string | null = null
  let ai: string | null = null
  for (const group of groupByFile(entries)) {
    if (!('main' in group.file)) continue
    for (const entry of group.entries) {
      const parsed = parse(entry)
      if (parsed.kind !== 'known') continue
      if (parsed.entry.type === 'custom-title') custom = parsed.entry.customTitle
      if (parsed.entry.type === 'ai-title') ai = parsed.entry.aiTitle
    }
  }
  return custom ?? ai
}
