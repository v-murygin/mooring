import { describe, expect, it } from 'vitest'

import { ItemStore } from './items'

describe('ItemStore', () => {
  it('started then completed merges', () => {
    const store = new ItemStore()
    store.apply([
      { op: 'started', id: 't1', kind: 'tool', turn: 'u1', status: 'running', name: 'Bash',
        tool_kind: 'command', title: 'ls', input: { command: 'ls' } },
    ])
    store.apply([
      { op: 'completed', id: 't1', status: 'done',
        output: { text: 'a', truncated: false, is_error: false } },
    ])
    expect(store.top()).toEqual([
      { id: 't1', kind: 'tool', turn: 'u1', status: 'done', name: 'Bash', tool_kind: 'command',
        title: 'ls', input: { command: 'ls' },
        output: { text: 'a', truncated: false, is_error: false } },
    ])
  })

  it('a completed update makes an item it has not seen, and an update with no kind is dropped', () => {
    const store = new ItemStore()
    store.apply([{ op: 'completed', id: 'n1', kind: 'notice', notice_kind: 'divider', text: 'x' }])
    store.apply([{ op: 'completed', id: 'ghost', status: 'done' }])
    store.apply([{ op: 'delta', id: 'ghost', text: 'x' }])
    expect(store.top().map((i) => i.id)).toEqual(['n1'])
  })

  it('delta appends text', () => {
    const store = new ItemStore()
    store.apply([{ op: 'started', id: 'm1/0', kind: 'message', text: 'Hel' }])
    store.apply([{ op: 'delta', id: 'm1/0', text: 'lo' }, { op: 'delta', id: 'm1/0', text: '!' }])
    expect(store.top()[0]).toMatchObject({ id: 'm1/0', text: 'Hello!' })
  })

  it('null clears a field', () => {
    const store = new ItemStore()
    store.apply([{ op: 'started', id: 't1', kind: 'tool', request_id: 'r1', detail: { command: 'ls' } }])
    store.apply([{ op: 'completed', id: 't1', request_id: null, detail: null }])
    const [tool] = store.top()
    expect(tool).not.toHaveProperty('request_id')
    expect(tool).not.toHaveProperty('detail')
  })

  it('a cleared text is empty, not missing', () => {
    const store = new ItemStore()
    store.apply([{ op: 'started', id: 'm1/0', kind: 'message', text: 'x' }])
    store.apply([{ op: 'completed', id: 'm1/0', text: null }])
    expect(store.top()[0]).toMatchObject({ text: '' })
  })

  it('children keep their order under their parent', () => {
    const store = new ItemStore()
    store.apply([
      { op: 'started', id: 's1', kind: 'subagent', agent_type: 'Explore' },
      { op: 'started', id: 'c2', kind: 'tool', parent: 's1' },
      { op: 'started', id: 'm9/0', kind: 'message' },
      { op: 'started', id: 'c1', kind: 'tool', parent: 's1' },
      { op: 'completed', id: 'c2', status: 'done' },
    ])
    expect(store.top().map((i) => i.id)).toEqual(['s1', 'm9/0'])
    expect(store.children('s1').map((i) => i.id)).toEqual(['c2', 'c1'])
    expect(store.children('m9/0')).toEqual([])
  })

  it('requests finds the tool and forgets it once cleared', () => {
    const store = new ItemStore()
    store.apply([
      { op: 'started', id: 't1', kind: 'tool', request_id: 'r1' },
      { op: 'started', id: 'p1', kind: 'plan', request_id: 'r2' },
    ])
    expect(Object.fromEntries(Object.entries(store.requests()).map(([r, i]) => [r, i.id]))).toEqual({ r1: 't1', r2: 'p1' })
    store.apply([{ op: 'completed', id: 't1', request_id: null }])
    expect(Object.keys(store.requests())).toEqual(['r2'])
    store.apply([{ op: 'completed', id: 'p1', request_id: 'r4' }])
    expect(Object.keys(store.requests())).toEqual(['r4'])
    expect(store.requests().r4.id).toBe('p1')
  })

  it('requests lists the items that carry one, as they are now', () => {
    const store = new ItemStore()
    store.apply([
      { op: 'started', id: 't1', kind: 'tool', request_id: 'r1' },
      { op: 'started', id: 't2', kind: 'tool' },
    ])
    expect(Object.keys(store.requests())).toEqual(['r1'])
    store.apply([{ op: 'completed', id: 't1', title: 'ls' }])
    expect(store.requests().r1).toBe(store.get('t1'))
    store.apply([{ op: 'completed', id: 't1', request_id: null }])
    expect(store.requests()).toEqual({})
  })

  it('newestTop gives the item of a kind last made or changed', () => {
    const store = new ItemStore()
    expect(store.newestTop('todo')).toBeNull()
    store.apply([
      { op: 'started', id: 'd1', kind: 'todo', todos: [{ text: 'a', status: 'pending', active: null }] },
      { op: 'started', id: 'd2', kind: 'todo', todos: [] },
    ])
    expect(store.newestTop('todo')?.id).toBe('d2')
    store.apply([{ op: 'completed', id: 'd1', todos: [{ text: 'a', status: 'completed', active: null }] }])
    expect(store.newestTop('todo')?.id).toBe('d1')
    expect(store.newestTop('tool')).toBeNull()
  })

  it('a status patch on an older item leaves newestTop at the newer one', () => {
    const store = new ItemStore()
    store.apply([
      { op: 'started', id: 'd1', kind: 'todo', status: 'running', todos: [] },
      { op: 'started', id: 'd2', kind: 'todo', todos: [] },
    ])
    store.apply([{ op: 'completed', id: 'd1', status: 'done', ended_at: '2026-05-01T10:00:00Z' }])
    expect(store.newestTop('todo')?.id).toBe('d2')
    store.apply([{ op: 'started', id: 'm1/0', kind: 'message', text: 'a' }, { op: 'started', id: 'm2/0', kind: 'message', text: 'b' }])
    store.apply([{ op: 'delta', id: 'm1/0', text: 'c' }])
    expect(store.newestTop('message')?.id).toBe('m1/0')
  })

  it('an update ignores a field its item has no use for', () => {
    const store = new ItemStore()
    store.apply([{ op: 'started', id: 't1', kind: 'tool', status: 'running', title: 'ls' }])
    const [tool] = store.top()
    store.apply([{ op: 'completed', id: 't1', status: 'done', todos: [], text: 'x', notice_kind: 'divider' }])
    const [done] = store.top()
    expect(done).toEqual({ ...tool, status: 'done' })
    store.apply([{ op: 'started', id: 'n1', kind: 'notice', notice_kind: 'divider', name: 'x', text: 't' }])
    expect(store.top()[1]).toEqual({ id: 'n1', kind: 'notice', notice_kind: 'divider', text: 't' })
    store.apply([{ op: 'completed', id: 't1', todos: [] }])
    expect(store.top()[0]).toBe(done)
  })

  it('an unchanged item keeps its object', () => {
    const store = new ItemStore()
    store.apply([
      { op: 'started', id: 'u1', kind: 'user', text: 'hi', images: [{ mime: 'image/png' }] },
      { op: 'started', id: 't1', kind: 'tool', status: 'running' },
    ])
    const [user, tool] = store.top()
    const version = store.version
    store.apply([
      { op: 'started', id: 'u1', kind: 'user', text: 'hi', images: [{ mime: 'image/png' }] },
      { op: 'completed', id: 't1', status: 'done' },
    ])
    const [user2, tool2] = store.top()
    expect(user2).toBe(user)
    expect(tool2).not.toBe(tool)
    expect(store.version).toBeGreaterThan(version)
  })

  it('an update that changes nothing leaves the version and the lists alone', () => {
    const store = new ItemStore()
    store.apply([{ op: 'started', id: 'u1', kind: 'user', text: 'hi' }])
    const version = store.version
    const top = store.top()
    store.apply([{ op: 'started', id: 'u1', kind: 'user', text: 'hi' }])
    expect(store.version).toBe(version)
    expect(store.top()).toBe(top)
  })

  it('get finds an item at any depth by its id', () => {
    const store = new ItemStore()
    store.apply([
      { op: 'started', id: 's1', kind: 'subagent', agent_type: 'Explore' },
      { op: 'started', id: 't1', kind: 'tool', parent: 's1', name: 'Read', tool_kind: 'read', title: 'a' },
    ])
    expect(store.get('t1')).toMatchObject({ id: 't1', parent: 's1' })
    expect(store.get('s1')).toBe(store.top()[0])
    expect(store.get('nope')).toBeNull()
  })

  it('a replayed started after a live completed keeps the final status', () => {
    const store = new ItemStore()
    const started = { op: 'started', id: 't1', kind: 'tool', name: 'Bash', tool_kind: 'command', title: 'ls',
      status: 'running' } as const
    store.apply([started])
    store.apply([{ op: 'completed', id: 't1', status: 'error',
      output: { text: 'no', truncated: false, is_error: true } }])
    store.apply([started])
    expect(store.get('t1')).toMatchObject({ status: 'error', output: { text: 'no' } })
    // A completed may still change it.
    store.apply([{ op: 'completed', id: 't1', status: 'done' }])
    expect(store.get('t1')?.status).toBe('done')
  })
})
