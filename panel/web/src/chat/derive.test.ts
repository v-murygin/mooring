/// <reference types="node" />
import { describe, expect, it } from 'vitest'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'

import { deriveLive } from './derive'
import { buildConversation, type ChatFrameEntry, type FileDescriptor } from './model'
import { entriesFromJsonl } from './__fixtures__/load'

// jsdom replaces the global `URL`, and node:fs refuses its objects: read through a path.
const here = (relative: string) => fileURLToPath(new URL(relative, import.meta.url).href)
const MAIN = { main: 's1' } as const
const fixture = (name: string, file: FileDescriptor = MAIN) =>
  entriesFromJsonl(readFileSync(here(`./__fixtures__/${name}`), 'utf8'), file)

function lines(objects: unknown[], file: FileDescriptor = MAIN): ChatFrameEntry[] {
  let start = 0
  return objects.map((o) => {
    const line = JSON.stringify(o)
    const entry = { file, start, end: start + line.length + 1, line }
    start = entry.end
    return entry
  })
}

const use = (id: string, name: string, input: unknown) => ({
  type: 'assistant', uuid: `a-${id}`,
  message: { id: `m-${id}`, role: 'assistant', content: [{ type: 'tool_use', id, name, input }] },
})
const result = (id: string, toolUseResult: unknown, content = 'ok', isError = false) => ({
  type: 'user', uuid: `u-${id}`, toolUseResult,
  message: { role: 'user', content: [{ type: 'tool_result', tool_use_id: id, content, is_error: isError }] },
})

describe('deriveLive todos', () => {
  it('a session with the todo tools on parses: the Task-tools fixture gives its list', () => {
    const entries = fixture('recorded-todos.jsonl')
    // The chat draws no unknown rows for it (data-flow-records are metadata).
    const raws = buildConversation(entries, { debug: false }).filter((i) => i.kind === 'raw')
    expect(raws).toEqual([])
    expect(deriveLive(entries).todos).toEqual([
      { content: 'Read the notes', status: 'completed', activeForm: 'Reading the notes' },
      { content: 'Write a short summary', status: 'in_progress', activeForm: 'Writing a short summary' },
      { content: 'Check the summary', status: 'pending', activeForm: 'Checking the summary' },
    ])
  })

  it('reads the main file only', () => {
    const entries = fixture('recorded-todos.jsonl', { subagent: 'agent-1', tool_use_id: null, agent_type: 'Explore' })
    expect(deriveLive(entries).todos).toBeNull()
  })

  it('takes the list from TodoWrite, and the newest source wins', () => {
    const write = use('w1', 'TodoWrite', { todos: [
      { content: 'Run tests', status: 'in_progress', activeForm: 'Running tests' },
      { content: 'Ship', status: 'pending' },
    ] })
    expect(deriveLive(lines([write])).todos).toEqual([
      { content: 'Run tests', status: 'in_progress', activeForm: 'Running tests' },
      { content: 'Ship', status: 'pending' },
    ])
    const create = use('t1', 'TaskCreate', { subject: 'Later task', activeForm: 'Doing it' })
    const created = result('t1', { task: { id: '1', subject: 'Later task' } })
    expect(deriveLive(lines([write, create, created])).todos).toEqual([
      { content: 'Later task', status: 'pending', activeForm: 'Doing it' },
    ])
  })

  it('a refused or failed call changes nothing, and deleted drops a task', () => {
    const entries = lines([
      use('t1', 'TaskCreate', { subject: 'One' }), result('t1', { task: { id: '1' } }),
      use('t2', 'TaskCreate', { subject: 'Two' }), result('t2', null, 'Task #2 created successfully: Two'),
      use('u1', 'TaskUpdate', { taskId: '1', status: 'completed' }), result('u1', null, 'denied', true),
      use('u2', 'TaskUpdate', { taskId: '2', status: 'in_progress' }), result('u2', { success: false }),
      use('u3', 'TaskUpdate', { taskId: '1', status: 'deleted' }), result('u3', { success: true }),
    ])
    expect(deriveLive(entries).todos).toEqual([{ content: 'Two', status: 'pending' }])
  })

  it('an unknown shape gives null, never an error', () => {
    const odd = use('w1', 'TodoWrite', { todos: [{ content: 'x', status: 'someday' }] })
    expect(deriveLive(lines([odd])).todos).toBeNull()
    expect(deriveLive(lines([{ type: 'data-flow-records', v: 2 }, { type: 'brand-new' }])).todos).toBeNull()
    expect(deriveLive([{ file: MAIN, start: 0, end: 4, line: '{no' }])).toEqual({
      permissionMode: null, modeAt: null, model: null, contextTokens: null, todos: null,
    })
  })
})

const assistant = (id: string, model: string, usage: unknown, extra: Record<string, unknown> = {}) => ({
  type: 'assistant', uuid: `a-${id}`, ...extra,
  message: { id: `m-${id}`, role: 'assistant', model, usage, content: [{ type: 'text', text: 'ok' }] },
})
const usage = (input: number, creation: number, read: number) => ({
  input_tokens: input, cache_creation_input_tokens: creation, cache_read_input_tokens: read, output_tokens: 9,
})

describe('deriveLive mode, model and context', () => {
  it('takes the tokens and model from the last main-file assistant usage', () => {
    const facts = deriveLive(fixture('recorded-full-session.jsonl'))
    // The last assistant entry: input 2, cache creation 52759, cache read 29286.
    expect(facts.contextTokens).toBe(2 + 52759 + 29286)
    expect(facts.model).toBe('claude-sonnet-5-5')
    expect(facts.permissionMode).toBe('acceptEdits')
  })

  it("ignores a subagent's usage, in its own file or as a sidechain line", () => {
    const main = lines([assistant('1', 'claude-opus-5-5', usage(1, 2, 3))])
    const sub = lines([assistant('2', 'claude-haiku-5-5', usage(500, 500, 500))],
      { subagent: 'agent-1', tool_use_id: null, agent_type: 'Explore' })
    const side = lines([assistant('3', 'claude-haiku-5-5', usage(900, 0, 0), { isSidechain: true })])
    const facts = deriveLive([...main, ...sub, ...side])
    expect(facts.contextTokens).toBe(6)
    expect(facts.model).toBe('claude-opus-5-5')
  })

  it('a compact_boundary after the usage resets it to null, until the next reply', () => {
    const before = fixture('recorded-full-session.jsonl').slice(0, 123)
    expect(deriveLive(before).contextTokens).toBeNull()
    const entries = lines([
      assistant('1', 'claude-opus-5-5', usage(1, 2, 3)),
      { type: 'system', subtype: 'compact_boundary', content: 'Conversation compacted' },
    ])
    expect(deriveLive(entries).contextTokens).toBeNull()
    expect(deriveLive(entries).model).toBe('claude-opus-5-5')
    const after = lines([...entries.map((e) => JSON.parse(e.line)), assistant('2', 'claude-opus-5-5', usage(4, 0, 0))])
    expect(deriveLive(after).contextTokens).toBe(4)
  })

  it('a synthetic assistant entry moves neither model nor context', () => {
    const entries = lines([
      assistant('1', 'claude-opus-5-5', usage(10, 0, 0)),
      assistant('2', '<synthetic>', usage(0, 0, 0)),
    ])
    expect(deriveLive(entries)).toMatchObject({ model: 'claude-opus-5-5', contextTokens: 10 })
  })

  it("permission-mode `default` reads as manual, and the newest line wins", () => {
    expect(deriveLive(fixture('recorded-todos.jsonl')).permissionMode).toBe('manual')
    const entries = lines([
      { type: 'permission-mode', permissionMode: 'default' },
      { type: 'user', permissionMode: 'plan', message: { role: 'user', content: 'go' } },
    ])
    expect(deriveLive(entries).permissionMode).toBe('plan')
    expect(deriveLive(lines([
      ...entries.map((e) => JSON.parse(e.line)), { type: 'permission-mode', permissionMode: 'acceptEdits' },
    ])).permissionMode).toBe('acceptEdits')
  })

  it("the mode's time is its user entry's, or for a permission-mode line the newest before it", () => {
    const entries = lines([
      { type: 'permission-mode', permissionMode: 'auto' },
      { type: 'user', timestamp: '2026-11-20T10:00:00Z', permissionMode: 'plan', message: { role: 'user', content: 'go' } },
      assistant('1', 'claude-opus-5-5', usage(1, 0, 0), { timestamp: '2026-11-20T10:00:05Z' }),
    ])
    expect(deriveLive(lines([JSON.parse(entries[0].line)]))).toMatchObject({ permissionMode: 'auto', modeAt: null })
    expect(deriveLive(entries)).toMatchObject({ permissionMode: 'plan', modeAt: '2026-11-20T10:00:00Z' })
    const flushed = lines([
      ...entries.map((e) => JSON.parse(e.line)), { type: 'permission-mode', permissionMode: 'acceptEdits' },
    ])
    expect(deriveLive(flushed)).toMatchObject({ permissionMode: 'acceptEdits', modeAt: '2026-11-20T10:00:05Z' })
    // A subagent's line moves no time.
    const side = lines([...flushed.map((e) => JSON.parse(e.line)),
      assistant('2', 'claude-haiku-5-5', usage(1, 0, 0), { isSidechain: true, timestamp: '2026-11-20T11:00:00Z' })])
    expect(deriveLive(side).modeAt).toBe('2026-11-20T10:00:05Z')
  })

  it('a main file with none of them gives nulls', () => {
    expect(deriveLive(lines([{ type: 'brand-new' }, { type: 'assistant', message: 'odd' }]))).toEqual({
      permissionMode: null, modeAt: null, model: null, contextTokens: null, todos: null,
    })
  })
})
