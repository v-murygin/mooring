import { describe, expect, it } from 'vitest'

import { TURN_UPDATES } from '@/chat/__fixtures__/items'
import { ChatStream } from './chatStream'
import type { ChatFrame } from './sessionSocket'

const frame = (extra: Partial<ChatFrame> = {}): ChatFrame => ({ t: 'chat', items: [], ...extra })

describe('ChatStream', () => {
  it('frames apply to the store', () => {
    const s = new ChatStream()
    s.push(frame({ items: TURN_UPDATES.slice(0, 3) }))
    s.push(frame({ items: TURN_UPDATES.slice(3, 5) }))
    expect(s.store.top().map((item) => item.id)).toEqual(['u-1', 'm-1/0', 'm-1/1', 'toolu_bash'])
    expect(s.store.top()[3]).toMatchObject({ status: 'done', output: { text: 'all green' } })
  })

  it('since is the last one a frame carried', () => {
    const s = new ChatStream()
    expect(s.since()).toEqual({})
    s.push(frame({ since: { 'main:s1': 120 } }))
    s.push(frame({ items: TURN_UPDATES.slice(0, 1) }))
    expect(s.since()).toEqual({ 'main:s1': 120 })
    s.push(frame({ since: { 'main:s1': 300, 'subagent:a1': 40 } }))
    expect(s.since()).toEqual({ 'main:s1': 300, 'subagent:a1': 40 })
  })

  it('replay_done sets loaded', () => {
    const s = new ChatStream()
    s.push(frame({ items: TURN_UPDATES.slice(0, 2) }))
    expect(s.loaded).toBe(false)
    s.push(frame({ replay_done: true }))
    expect(s.loaded).toBe(true)
    s.push(frame({ items: TURN_UPDATES.slice(2, 3) }))
    expect(s.loaded).toBe(true)
  })

  it('test_duplicate_updates_upsert', () => {
    // A viewer reloads during a turn: the replay sends again what the live frames sent, and
    // the tool that ran across the reload ends once, with its output.
    const s = new ChatStream()
    s.push(frame({ items: TURN_UPDATES.slice(0, 4) }))
    s.push(frame({ items: TURN_UPDATES.slice(0, 5), replay_done: true }))
    s.push(frame({ items: TURN_UPDATES.slice(4, 5) }))
    const ids = s.store.top().map((item) => item.id)
    expect(ids).toEqual(['u-1', 'm-1/0', 'm-1/1', 'toolu_bash'])
    expect(s.store.top()[3]).toMatchObject({ status: 'done', output: { text: 'all green', is_error: false } })
  })

  it('facts merge, and a key a frame sets to null is cleared', () => {
    const s = new ChatStream()
    expect(s.facts).toBeNull()
    s.push(frame({ facts: { title: 'Fix it', model: 'claude-opus-5-5', context_tokens: 10 } }))
    s.push(frame({ facts: { context_tokens: null } }))
    expect(s.facts).toEqual({ title: 'Fix it', model: 'claude-opus-5-5', context_tokens: null })
  })

  it('a malformed frame or update changes nothing', () => {
    const s = new ChatStream()
    const before = s.store.version
    s.push({ t: 'chat', items: 'nope' } as unknown as ChatFrame)
    s.push(frame({ items: [{ op: 'nope', id: 'x' }, { op: 'started', kind: 'user' }, null] as never }))
    s.push(frame({ since: [1, 2] as never, facts: 'x' as never }))
    expect(s.store.version).toBe(before)
    expect(s.since()).toEqual({})
    expect(s.facts).toBeNull()
  })

  it('reset drops the items and facts of another stream before the frame is taken', () => {
    // A tab that watched an ACP session live attaches again after it ended: the read sends
    // the conversation under the one-shot's ids, and the tab shows it once.
    const s = new ChatStream()
    s.push(frame({
      items: [{ op: 'completed', id: 'tok:i1', kind: 'message', text: 'hello', status: 'done' }],
      facts: { title: 'live', context_tokens: 7 },
      since: { 'updates:tok': 1 },
      replay_done: true,
    }))
    const before = s.store.version
    s.push(frame({
      reset: true,
      items: [{ op: 'completed', id: 'load:i1', kind: 'message', text: 'hello', status: 'done' }],
    }))
    expect(s.store.top().map((item) => item.id)).toEqual(['load:i1'])
    expect(s.store.get('tok:i1')).toBeNull()
    expect(s.store.version).toBeGreaterThan(before)
    expect(s.facts).toBeNull()
    s.push(frame({ facts: { title: 'read' }, since: { 'updates:load': 1 } }))
    expect(s.facts).toEqual({ title: 'read' })
    expect(s.since()).toEqual({ 'updates:load': 1 })
    expect(s.loaded).toBe(true)
  })
})
