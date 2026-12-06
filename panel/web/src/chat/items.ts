// The neutral chat item format (docs/reference/chat-items.md). The agent on the Mac makes
// these updates for every kind of agent; the panel keeps them in an ItemStore and renders
// only them. The constants repeat agent/wm_agent/chat_items.py, and
// tests/test_chat_items_contract.py keeps the two lists equal.

export const KINDS = ['user', 'message', 'thinking', 'tool', 'plan', 'todo', 'subagent', 'notice'] as const
export const TOOL_KINDS = ['read', 'edit', 'command', 'search', 'fetch', 'mcp', 'other'] as const
export const STATUSES = ['running', 'done', 'error', 'cancelled'] as const
export const OPS = ['started', 'delta', 'completed'] as const
export const NOTICE_KINDS = ['divider', 'summary', 'attachment', 'error', 'other'] as const
export const TODO_STATUSES = ['pending', 'in_progress', 'completed'] as const
export const FACT_KEYS = ['title', 'model', 'context_tokens'] as const
// Counted in Unicode code points, as the agent cuts.
export const TEXT_MAX_CHARS = 32 * 1024

/** The fields every item may carry, and the fields each kind adds. An update's field outside
 *  these is not a field of that item. */
export const COMMON_FIELDS = ['turn', 'parent', 'status', 'started_at', 'ended_at'] as const
export const KIND_FIELDS = {
  user: ['text', 'images', 'fork_at', 'truncated'],
  message: ['text', 'truncated'],
  thinking: ['text', 'truncated'],
  tool: ['name', 'tool_kind', 'title', 'input', 'detail', 'output', 'request_id', 'truncated'],
  plan: ['text', 'request_id', 'truncated'],
  todo: ['todos'],
  subagent: ['agent_type', 'title', 'output'],
  notice: ['notice_kind', 'text', 'truncated'],
} as const

export type Kind = (typeof KINDS)[number]
export type ToolKind = (typeof TOOL_KINDS)[number]
export type Status = (typeof STATUSES)[number]
export type Op = (typeof OPS)[number]
export type NoticeKind = (typeof NOTICE_KINDS)[number]
export type TodoStatus = (typeof TODO_STATUSES)[number]

export type Todo = { text: string; status: TodoStatus; active: string | null }
export type ToolOutput = { text: string; truncated: boolean; is_error: boolean }
/** What the panel renders of a tool, by `tool_kind`: `command` has `command`; `edit` has
 *  `path` and `changes`, or `path` and `diff`; `read` has `path`; `search` has `pattern` and
 *  `path`; `fetch` has `url` or `query`; `mcp` has `server` and `tool`. */
export type ToolDetail = {
  command?: string
  path?: string | null
  changes?: { old: string; new: string }[]
  diff?: string
  pattern?: string
  url?: string
  query?: string
  server?: string
  tool?: string
}

/** What every item may carry. An absent field is a field that is null. */
type Common = {
  id: string
  turn?: string
  parent?: string
  status?: Status
  started_at?: string
  ended_at?: string
}

export type UserItem = Common & {
  kind: 'user'
  text: string
  images?: { mime: string }[]
  fork_at?: string
  truncated?: boolean
}
export type MessageItem = Common & { kind: 'message'; text: string; truncated?: boolean }
export type ThinkingItem = Common & { kind: 'thinking'; text: string; truncated?: boolean }
export type ToolItem = Common & {
  kind: 'tool'
  name: string
  tool_kind: ToolKind
  title: string
  input?: unknown
  detail?: ToolDetail
  output?: ToolOutput
  request_id?: string
  /** `input` or `detail` was cut; `output` keeps its own flag. */
  truncated?: boolean
}
export type PlanItem = Common & {
  kind: 'plan'
  text: string
  request_id?: string
  truncated?: boolean
}
export type TodoItem = Common & { kind: 'todo'; todos: Todo[] }
export type SubagentItem = Common & {
  kind: 'subagent'
  agent_type?: string
  title?: string
  output?: ToolOutput
}
export type NoticeItem = Common & {
  kind: 'notice'
  notice_kind: NoticeKind
  text: string
  truncated?: boolean
}

export type ChatItem =
  | UserItem
  | MessageItem
  | ThinkingItem
  | ToolItem
  | PlanItem
  | TodoItem
  | SubagentItem
  | NoticeItem

/** Every field an item of any kind may carry, as an update sends it: null clears one. */
type AnyFields = Omit<Common, 'id'> & {
  text: string
  truncated: boolean
  images: { mime: string }[]
  fork_at: string
  name: string
  tool_kind: ToolKind
  title: string
  input: unknown
  detail: ToolDetail
  output: ToolOutput
  request_id: string
  todos: Todo[]
  agent_type: string
  notice_kind: NoticeKind
}
type Fields = { [K in keyof AnyFields]?: AnyFields[K] | null }

export type ItemUpdate =
  | ({ op: 'started'; id: string; kind: Kind } & Fields)
  | { op: 'delta'; id: string; text: string }
  | ({ op: 'completed'; id: string; kind?: Kind } & Fields)

/** What a frame says about the session beside its items; a key the agent does not know is
 *  null or absent. */
export type ChatFacts = {
  title?: string | null
  model?: string | null
  context_tokens?: number | null
}

/** What an item of each kind holds before an update sets it, and what a null leaves there:
 *  a text and a todo list are always present. */
const KIND_DEFAULTS: Record<Kind, Record<string, unknown>> = {
  user: { text: '' },
  message: { text: '' },
  thinking: { text: '' },
  tool: { name: '', tool_kind: 'other', title: '' },
  plan: { text: '' },
  todo: { todos: [] },
  subagent: {},
  notice: { notice_kind: 'other', text: '' },
}

/** The fields whose change makes an item the `newestTop` of its kind: its content, not the
 *  patches of its status, end time or output. */
const MAIN_FIELDS: Record<Kind, readonly string[]> = {
  user: ['text'],
  message: ['text'],
  thinking: ['text'],
  tool: ['input', 'detail'],
  plan: ['text'],
  todo: ['todos'],
  subagent: ['agent_type', 'title'],
  notice: ['text'],
}

/** The statuses an item ends with. */
const FINAL: ReadonlySet<Status> = new Set<Status>(['done', 'error', 'cancelled'])

function equal(a: unknown, b: unknown): boolean {
  if (a === b) return true
  if (typeof a !== 'object' || typeof b !== 'object' || a === null || b === null) return false
  if (Array.isArray(a) !== Array.isArray(b)) return false
  const x = a as Record<string, unknown>
  const y = b as Record<string, unknown>
  const keys = Object.keys(x)
  return keys.length === Object.keys(y).length && keys.every((k) => k in y && equal(x[k], y[k]))
}

type View = { top: ChatItem[]; children: Map<string, ChatItem[]> }

/** The items of one chat, by id. `apply` merges updates in; an item that an update leaves as
 *  it was keeps its object, so a memoised row does not redraw. */
export class ItemStore {
  /** Bumped on every change. */
  version = 0
  #items = new Map<string, ChatItem>()
  #requests = new Map<string, string>()
  #touchedTop = new Map<Kind, string>()
  #view: (View & { version: number }) | null = null

  apply(updates: ItemUpdate[]): void {
    let changed = false
    for (const update of updates) {
      const before = this.#items.get(update.id)
      let after: ChatItem | null
      if (update.op === 'delta') {
        after = before && 'text' in before ? { ...before, text: before.text + update.text } : null
      } else {
        after = this.#merge(before, update)
      }
      if (after === null || after === before) continue
      this.#items.set(update.id, after)
      const content = (item: ChatItem | undefined, key: string) => (item as Record<string, unknown> | undefined)?.[key]
      if (!after.parent && (!before || MAIN_FIELDS[after.kind].some((key) => !equal(content(before, key), content(after, key))))) {
        this.#touchedTop.set(after.kind, after.id)
      }
      this.#track(before, after)
      changed = true
    }
    if (changed) this.version += 1
  }

  /** Drops every item: the next updates make the chat anew. */
  clear(): void {
    this.#items.clear()
    this.#requests.clear()
    this.#touchedTop.clear()
    this.#view = null
    this.version += 1
  }

  /** The item with this id, at any depth. */
  get(id: string): ChatItem | null {
    return this.#items.get(id) ?? null
  }

  /** How many items it holds, at any depth. */
  get size(): number {
    return this.#items.size
  }

  /** The items without a parent, in the order they were first seen. */
  top(): ChatItem[] {
    return this.#build().top
  }

  /** The items that name `id` as their parent, in the order they were first seen. */
  children(id: string): ChatItem[] {
    return this.#build().children.get(id) ?? []
  }

  /** The items that carry an approval request, by request id. */
  requests(): Record<string, ChatItem> {
    const out: Record<string, ChatItem> = {}
    for (const [requestId, id] of this.#requests) {
      const item = this.#items.get(id)
      if (item) out[requestId] = item
    }
    return out
  }

  /** The item of `kind` without a parent that was made last or whose content changed
   *  last: the session's own, not a subagent's. */
  newestTop(kind: Kind): ChatItem | null {
    const id = this.#touchedTop.get(kind)
    const item = id === undefined ? undefined : this.#items.get(id)
    return item && !item.parent ? item : null
  }

  /** The item with `update` merged in, `before` itself when nothing changed, and null for an
   *  update of an item this store does not hold and cannot make. */
  #merge(before: ChatItem | undefined, update: ItemUpdate): ChatItem | null {
    if (update.op === 'delta') return null
    const kind = before?.kind ?? update.kind
    if (kind === undefined || !(KINDS as readonly string[]).includes(kind)) return null
    const { op: _op, id: _id, kind: _kind, ...sent } = update
    const allowed = new Set<string>([...COMMON_FIELDS, ...KIND_FIELDS[kind]])
    // A `started` sent again in a replay never takes back the end of an item that ended.
    const ended = update.op === 'started' && before?.status !== undefined && FINAL.has(before.status)
    const fields = Object.fromEntries(Object.entries(sent).filter(([key]) => allowed.has(key) && !(ended && key === 'status')))
    const next: Record<string, unknown> = before
      ? { ...before }
      : { id: update.id, kind, ...KIND_DEFAULTS[kind] }
    const kept = KIND_DEFAULTS[kind]
    let changed = !before
    for (const [key, value] of Object.entries(fields)) {
      if (value === undefined) continue
      if (value === null) {
        if (key in kept) {
          if (equal(next[key], kept[key])) continue
          next[key] = kept[key]
        } else if (key in next) {
          delete next[key]
        } else continue
        changed = true
      } else if (!equal(next[key], value)) {
        next[key] = value
        changed = true
      }
    }
    return changed ? (next as ChatItem) : (before as ChatItem)
  }

  #track(before: ChatItem | undefined, after: ChatItem): void {
    const was = before && 'request_id' in before ? before.request_id : undefined
    const now = 'request_id' in after ? after.request_id : undefined
    if (was === now) return
    if (was !== undefined && this.#requests.get(was) === after.id) this.#requests.delete(was)
    if (now !== undefined) this.#requests.set(now, after.id)
  }

  #build(): View {
    if (this.#view?.version === this.version) return this.#view
    const top: ChatItem[] = []
    const children = new Map<string, ChatItem[]>()
    for (const item of this.#items.values()) {
      if (!item.parent) {
        top.push(item)
        continue
      }
      const list = children.get(item.parent)
      if (list) list.push(item)
      else children.set(item.parent, [item])
    }
    this.#view = { version: this.version, top, children }
    return this.#view
  }
}
