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
    const entries = fixture('spike-todos.jsonl')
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
    const entries = fixture('spike-todos.jsonl', { subagent: 'agent-1', tool_use_id: null, agent_type: 'Explore' })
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
      permissionMode: null, model: null, contextTokens: null, todos: null,
    })
  })
})
