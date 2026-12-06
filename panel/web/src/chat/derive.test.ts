import { describe, expect, it } from 'vitest'

import { deriveLive, NO_FACTS } from './derive'
import { ItemStore, type ItemUpdate } from './items'

const store = (updates: ItemUpdate[]) => {
  const s = new ItemStore()
  s.apply(updates)
  return s
}

describe('deriveLive', () => {
  it('facts give model and context', () => {
    const facts = deriveLive(store([]), {
      title: 'Fix it', model: 'claude-opus-5-5', context_tokens: 81_000,
    })
    expect(facts).toEqual({ model: 'claude-opus-5-5', contextTokens: 81_000, todos: null, requests: {}, hasChat: false })
    // A compaction: the agent sends the context as unknown until the next answer.
    expect(deriveLive(store([]), { model: 'claude-opus-5-5', context_tokens: null }).contextTokens).toBeNull()
  })

  it('no facts and no items give nothing', () => {
    expect(deriveLive(store([]), null)).toEqual(NO_FACTS)
  })

  it('the newest todo item gives the todos', () => {
    const first = [{ text: 'Run tests', status: 'in_progress', active: 'Running tests' }] as const
    const second = [{ text: 'Later task', status: 'pending', active: null }] as const
    const s = store([
      { op: 'started', id: 'toolu_w1', kind: 'todo', todos: [...first] },
      { op: 'started', id: 'tasks:c1', kind: 'todo', todos: [...second] },
    ])
    expect(deriveLive(s, null).todos).toEqual(second)
    // The older list changes: it is the newest again.
    s.apply([{ op: 'completed', id: 'toolu_w1', todos: [{ ...first[0], status: 'completed' }] }])
    expect(deriveLive(s, null).todos).toEqual([{ text: 'Run tests', status: 'completed', active: 'Running tests' }])
    // A patch of its status alone does not make an item the newest.
    s.apply([{ op: 'completed', id: 'tasks:c1', status: 'done' }])
    expect(deriveLive(s, null).todos?.[0].text).toBe('Run tests')
  })

  it("a subagent's todo list is not the session's", () => {
    const s = store([
      { op: 'started', id: 'toolu_w1', kind: 'todo', todos: [{ text: 'Ship', status: 'pending', active: null }] },
      { op: 'started', id: 'toolu_task', kind: 'subagent', agent_type: 'Explore' },
      { op: 'started', id: 'toolu_w2', kind: 'todo', parent: 'toolu_task',
        todos: [{ text: 'Read the files', status: 'in_progress', active: null }] },
    ])
    expect(deriveLive(s, null).todos).toEqual([{ text: 'Ship', status: 'pending', active: null }])
    expect(deriveLive(store([
      { op: 'started', id: 'toolu_w2', kind: 'todo', parent: 'toolu_task', todos: [] },
    ]), null).todos).toBeNull()
  })

  it('requests follow the store', () => {
    const s = store([
      { op: 'started', id: 't1', kind: 'tool', name: 'Bash', tool_kind: 'command', request_id: 'r1' },
      { op: 'started', id: 'p1', kind: 'plan', text: 'Do it', request_id: 'r2' },
      { op: 'started', id: 't2', kind: 'tool', name: 'Read', tool_kind: 'read' },
    ])
    const live = deriveLive(s, null)
    expect(Object.keys(live.requests).sort()).toEqual(['r1', 'r2'])
    expect(live.requests.r1.id).toBe('t1')
    expect(live.requests.r2.id).toBe('p1')
    // The agent answers r1 and asks about r3 on the same plan.
    s.apply([
      { op: 'completed', id: 't1', request_id: null },
      { op: 'completed', id: 'p1', request_id: 'r3' },
    ])
    expect(Object.keys(deriveLive(s, null).requests)).toEqual(['r3'])
    expect(deriveLive(s, null).requests.r3.id).toBe('p1')
  })

  it('a request carries the item as it is now', () => {
    const s = store([{ op: 'started', id: 't1', kind: 'tool', tool_kind: 'command', request_id: 'r1', input: { command: 'ls' } }])
    s.apply([{ op: 'completed', id: 't1', input: { command: 'ls -la' } }])
    expect(deriveLive(s, null).requests.r1).toMatchObject({ input: { command: 'ls -la' } })
  })
})
