import { createContext, createElement, useCallback, useContext, useState, type ReactNode } from 'react'

import { entryValue, type ChatFrameEntry } from '@/chat/model'

/** Live facts read from the chat stream: what the session is doing
 *  now, where the row in core still says how it was launched. Nothing here
 *  is stored. */

export type Todo = {
  content: string
  status: 'pending' | 'in_progress' | 'completed'
  activeForm?: string
}

export type LiveFacts = {
  /** The newest `permission-mode` entry's or user entry's mode; `default`
   *  reads as `manual`. */
  permissionMode: string | null
  /** When that mode was written: the user entry's `timestamp`, or for a
   *  `permission-mode` entry (which has none) the newest one before it. */
  modeAt: string | null
  /** The last assistant entry's `message.model`. */
  model: string | null
  /** The last assistant usage: input + cache creation + cache read; reset to
   *  null by a later `compact_boundary`. */
  contextTokens: number | null
  /** The newest todo list, or null when none (or an unknown shape) was seen. */
  todos: Todo[] | null
}

/** A list with something left to do: what the todo bar is shown for. */
export const hasOpenTodos = (todos: Todo[] | null): boolean =>
  todos !== null && todos.some((t) => t.status !== 'completed')

export const NO_FACTS: LiveFacts = { permissionMode: null, modeAt: null, model: null, contextTokens: null, todos: null }

const STATUSES: readonly string[] = ['pending', 'in_progress', 'completed']

const isRecord = (v: unknown): v is Record<string, unknown> =>
  typeof v === 'object' && v !== null && !Array.isArray(v)

/** A `TodoWrite` input's list, or null for a shape this does not know. */
function todoWriteList(input: unknown): Todo[] | null {
  if (!isRecord(input) || !Array.isArray(input.todos)) return null
  const out: Todo[] = []
  for (const t of input.todos) {
    if (!isRecord(t) || typeof t.content !== 'string' || typeof t.status !== 'string'
      || !STATUSES.includes(t.status)) return null
    out.push({
      content: t.content, status: t.status as Todo['status'],
      ...(typeof t.activeForm === 'string' ? { activeForm: t.activeForm } : {}),
    })
  }
  return out
}

/** The text of a tool result's content, string or text blocks. */
function resultText(content: unknown): string {
  if (typeof content === 'string') return content
  if (!Array.isArray(content)) return ''
  return content.map((b) => (isRecord(b) && typeof b.text === 'string' ? b.text : '')).join('')
}

/** The newest todo list in the main file, from whichever came last:
 *  a `TodoWrite` call's `input.todos`, or the list the Task tools build
 *  - `TaskCreate` `{subject, activeForm}` gets its id from its
 *  result's `toolUseResult.task.id`, `TaskUpdate` `{taskId, status}` changes
 *  one once its result says it worked; status `deleted` drops it. A call is
 *  applied when its result arrives, so a refused one changes nothing. A shape
 *  this does not know makes the answer null (the bar hides), never an error. */
function todosOf(entries: ChatFrameEntry[]): Todo[] | null {
  type Task = Todo & { id: string }
  const tasks: Task[] = []
  const calls = new Map<string, { name: string; input: Record<string, unknown> }>()
  let written: Todo[] | null = null
  let latest: 'write' | 'tasks' | null = null
  let broken = false

  for (const entry of entries) {
    if (!('main' in entry.file)) continue
    const value = entryValue(entry)
    if (!isRecord(value) || !isRecord(value.message) || !Array.isArray(value.message.content)) continue
    for (const block of value.message.content) {
      if (!isRecord(block)) continue
      if (value.type === 'assistant' && block.type === 'tool_use' && typeof block.id === 'string'
        && typeof block.name === 'string') {
        if (block.name === 'TodoWrite') {
          written = todoWriteList(block.input)
          broken = written === null
          latest = 'write'
        } else if ((block.name === 'TaskCreate' || block.name === 'TaskUpdate') && isRecord(block.input)) {
          calls.set(block.id, { name: block.name, input: block.input })
        }
      } else if (value.type === 'user' && block.type === 'tool_result' && typeof block.tool_use_id === 'string') {
        const call = calls.get(block.tool_use_id)
        if (!call || block.is_error === true) continue
        calls.delete(block.tool_use_id)
        const result = isRecord(value.toolUseResult) ? value.toolUseResult : null
        if (call.name === 'TaskCreate') {
          const task = result && isRecord(result.task) ? result.task : null
          const id = task && typeof task.id === 'string' ? task.id
            : /Task #(\S+) created/.exec(resultText(block.content))?.[1]
          const subject = call.input.subject
          if (id === undefined || typeof subject !== 'string') { broken = true; continue }
          tasks.push({
            id, content: subject, status: 'pending',
            ...(typeof call.input.activeForm === 'string' ? { activeForm: call.input.activeForm } : {}),
          })
        } else {
          if (result?.success === false) continue
          const id = call.input.taskId
          const task = typeof id === 'string' ? tasks.find((t) => t.id === id) : undefined
          if (!task) continue
          const status = call.input.status
          if (status === 'deleted') {
            tasks.splice(tasks.indexOf(task), 1)
            latest = 'tasks'
            broken = false
            continue
          }
          if (typeof status === 'string' && STATUSES.includes(status)) task.status = status as Todo['status']
          else if (status !== undefined) { broken = true; continue }
          if (typeof call.input.subject === 'string') task.content = call.input.subject
          if (typeof call.input.activeForm === 'string') task.activeForm = call.input.activeForm
        }
        latest = 'tasks'
        broken = false
      }
    }
  }
  if (broken || latest === null) return null
  if (latest === 'write') return written
  return tasks.map((t) => ({
    content: t.content, status: t.status, ...(t.activeForm !== undefined ? { activeForm: t.activeForm } : {}),
  }))
}

const count = (v: unknown): number => (typeof v === 'number' && Number.isFinite(v) ? v : 0)

/** The facts from the MAIN file's entries; a sidechain line in it
 *  is a subagent's and counts for nothing.
 *
 *  - The mode is the newest of a `permission-mode` entry and a `user`
 *    entry's `permissionMode`: Shift+Tab writes no line, so a change shows up
 *    with the next prompt or the next flush, whichever comes first.
 *  - The model and context come from the last real assistant entry; the CLI's
 *    own `<synthetic>` ones (an API error, a refused turn) carry no usage. A
 *    `compact_boundary` after it puts the context back to unknown. */
export function deriveLive(entries: ChatFrameEntry[]): LiveFacts {
  let permissionMode: string | null = null
  let modeAt: string | null = null
  let written: string | null = null
  let model: string | null = null
  let contextTokens: number | null = null
  for (const entry of entries) {
    if (!('main' in entry.file)) continue
    const value = entryValue(entry)
    if (!isRecord(value) || value.isSidechain === true) continue
    if (typeof value.timestamp === 'string') written = value.timestamp
    if (value.type === 'permission-mode' || value.type === 'user') {
      if (typeof value.permissionMode === 'string' && value.permissionMode !== '') {
        permissionMode = value.permissionMode === 'default' ? 'manual' : value.permissionMode
        modeAt = written
      }
    } else if (value.type === 'assistant' && isRecord(value.message)) {
      const { model: id, usage } = value.message
      if (typeof id !== 'string' || id === '' || id === '<synthetic>') continue
      model = id
      if (isRecord(usage)) {
        contextTokens = count(usage.input_tokens) + count(usage.cache_creation_input_tokens)
          + count(usage.cache_read_input_tokens)
      }
    } else if (value.type === 'system' && value.subtype === 'compact_boundary') {
      contextTokens = null
    }
  }
  return { permissionMode, modeAt, model, contextTokens, todos: todosOf(entries) }
}

export const LiveFactsContext = createContext<LiveFacts>(NO_FACTS)

/** How the chat view hands its facts up to the provider; a no-op outside one. */
const PublishContext = createContext<(facts: LiveFacts) => void>(() => {})

export function useLiveFacts(): LiveFacts {
  return useContext(LiveFactsContext)
}

export function usePublishLiveFacts(): (facts: LiveFacts) => void {
  return useContext(PublishContext)
}

function same(a: LiveFacts, b: LiveFacts): boolean {
  return a.permissionMode === b.permissionMode && a.modeAt === b.modeAt && a.model === b.model
    && a.contextTokens === b.contextTokens
    && (a.todos === b.todos || JSON.stringify(a.todos) === JSON.stringify(b.todos))
}

/** Holds one screen's live facts. The chat view publishes into it and the
 *  composer reads from it - siblings under the Session frame, so the facts
 *  live above both. A publish equal to what is held changes nothing, so a
 *  chat frame that moves no fact re-renders no reader. */
export function LiveFactsProvider({ children }: { children: ReactNode }) {
  const [facts, setFacts] = useState<LiveFacts>(NO_FACTS)
  const publish = useCallback((next: LiveFacts) => {
    setFacts((was) => (same(was, next) ? was : next))
  }, [])
  return createElement(
    PublishContext.Provider, { value: publish },
    createElement(LiveFactsContext.Provider, { value: facts }, children),
  )
}
