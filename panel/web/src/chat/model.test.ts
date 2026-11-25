/// <reference types="node" />
import { describe, expect, it } from 'vitest'
import { readFileSync, readdirSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { buildConversation, conversationTitle, formatDuration, type ChatFrameEntry, type ConversationItem, type FileDescriptor } from './model'
import { entriesFromJsonl } from './__fixtures__/load'

// jsdom replaces the global `URL`, and node:fs refuses its objects: read through a path.
const here = (relative: string) => fileURLToPath(new URL(relative, import.meta.url).href)
const MAIN = { main: 's1' } as const
const fixture = (name: string) =>
  entriesFromJsonl(readFileSync(here(`./__fixtures__/${name}`), 'utf8'), MAIN)

/** Synthetic entries for one file, offsets laid end to end. */
function lines(file: FileDescriptor, objects: unknown[], from = 0): ChatFrameEntry[] {
  let start = from
  return objects.map((o) => {
    const line = JSON.stringify(o)
    const entry = { file, start, end: start + line.length + 1, line }
    start = entry.end
    return entry
  })
}

const tools = (items: ConversationItem[]) =>
  items.flatMap((i) => (i.kind === 'assistant' ? i.blocks : [])).flatMap((b) => (b.type === 'tool' ? [b.call] : []))

describe('entriesFromJsonl', () => {
  it('keeps an unterminated last line with true byte offsets', () => {
    const text = readFileSync(here('./__fixtures__/duplicate-assistant-response.jsonl'), 'utf8')
    const entries = entriesFromJsonl(text, MAIN)
    expect(text.endsWith('\n')).toBe(false)
    expect(entries).toHaveLength(5)
    expect(entries[4].end).toBe(new TextEncoder().encode(text).length)
    expect(entries.slice(1).every((e, i) => e.start === entries[i].end)).toBe(true)
  })
})

describe('buildConversation', () => {
  it('merges assistant blocks sharing message.id', () => {
    const items = buildConversation(fixture('duplicate-assistant-response.jsonl'), { debug: false })
    const assistant = items.filter((i) => i.kind === 'assistant')
    expect(assistant).toHaveLength(2)
    expect(JSON.stringify(assistant[0])).toContain('lol')
    expect(JSON.stringify(assistant[0]).match(/lol/g)).toHaveLength(1)
  })

  it("a call carries its entry's time and its result's, and no time where a line has none", () => {
    const use = { type: 'tool_use', id: 't1', name: 'Bash', input: { command: 'ls' } }
    const result = { type: 'tool_result', tool_use_id: 't1', content: 'ok' }
    const call = lines(MAIN, [
      { type: 'assistant', uuid: 'a1', timestamp: '2026-11-24T10:00:00Z', message: { id: 'm1', role: 'assistant', content: [use] } },
    ])
    expect(tools(buildConversation(call, { debug: false }))[0]).toMatchObject({ status: 'running', startedAt: '2026-11-24T10:00:00Z' })
    expect(tools(buildConversation(call, { debug: false }))[0].endedAt).toBeUndefined()
    // The result comes in a later frame.
    const later = lines(MAIN, [
      { type: 'user', uuid: 'u1', timestamp: '2026-11-24T10:00:03Z', message: { role: 'user', content: [result] } },
    ], call[0].end)
    const [done] = tools(buildConversation([...call, ...later], { debug: false }))
    expect(done).toMatchObject({ status: 'done', startedAt: '2026-11-24T10:00:00Z', endedAt: '2026-11-24T10:00:03Z' })
    expect(done.result).toEqual({ output: result, toolUseResult: undefined })
    const bare = lines(MAIN, [{ type: 'assistant', uuid: 'a2', message: { id: 'm2', role: 'assistant', content: [use] } }])
    expect(tools(buildConversation(bare, { debug: false }))[0].startedAt).toBeUndefined()
  })

  it('pairs a late tool_result', () => {
    const all = fixture('1-continue-run-ls-tool.jsonl')
    const resultAt = all.findIndex((e) => e.line.includes('"tool_result"'))
    const before = buildConversation(all.slice(0, resultAt), { debug: false })
    const after = buildConversation(all, { debug: false })
    const call = (items: typeof before) =>
      items.flatMap((i) => (i.kind === 'assistant' ? i.blocks : [])).find((b) => b.type === 'tool')
    expect(call(before)).toMatchObject({ call: { name: 'LS', status: 'running' } })
    expect(call(after)).toMatchObject({ call: { name: 'LS', status: 'done' } })
  })

  it('an unknown entry and block type render collapsed', () => {
    const entries: ChatFrameEntry[] = [
      { file: MAIN, start: 0, end: 40, line: '{"type":"brand-new","uuid":"x1"}' },
      { file: MAIN, start: 40, end: 200, line: JSON.stringify({ type: 'assistant', uuid: 'x2',
        message: { id: 'm1', role: 'assistant', content: [{ type: 'mystery', payload: 1 }] } }) },
    ]
    const items = buildConversation(entries, { debug: false })
    expect(items[0]).toMatchObject({ kind: 'raw', reason: 'unknown' })
    expect(items[1]).toMatchObject({ kind: 'assistant', blocks: [{ type: 'unknown' }] })
  })

  it('replay then live append does not duplicate', () => {
    const all = fixture('task_sdk.jsonl')
    const replayed = [...all.slice(0, 6), ...all.slice(4)]     // overlap by (file, start)
    const copied = all.map((e, i) => (i === 7 ? { ...e, start: e.start + 100000, end: e.end + 100000 } : e))
    expect(buildConversation(replayed, { debug: false })).toEqual(buildConversation(all, { debug: false }))
    expect(buildConversation([...all, copied[7]], { debug: false })).toEqual(buildConversation(all, { debug: false }))  // same uuid
  })

  it('groups subagent files under the parent card', () => {
    const main = fixture('task_sdk.jsonl')
    const taskId = tools(buildConversation(main, { debug: false })).find((c) => c.name === 'Task')!.id
    const sub = (toolUseId: string): ChatFrameEntry[] =>
      lines({ subagent: 'a1', tool_use_id: toolUseId, agent_type: 'general-purpose' }, [
        { type: 'user', uuid: 'sa-1', isSidechain: true, message: { role: 'user', content: 'Search the web' } },
        { type: 'assistant', uuid: 'sa-2', isSidechain: true,
          message: { id: 'sm1', role: 'assistant', content: [{ type: 'text', text: 'Searching' }] } },
        { type: 'assistant', uuid: 'sa-3', isSidechain: true,
          message: { id: 'sm1', role: 'assistant', content: [{ type: 'text', text: 'Found three items' }] } },
      ])

    const grouped = buildConversation([...main, ...sub(taskId)], { debug: false })
    const task = tools(grouped).find((c) => c.id === taskId)!
    expect(task.children.map((c) => c.kind)).toEqual(['user', 'assistant'])
    expect(grouped.some((i) => i.kind === 'subagents')).toBe(false)
    expect(grouped).toHaveLength(buildConversation(main, { debug: false }).length)

    const orphan = buildConversation([...main, ...sub('toolu_elsewhere')], { debug: false })
    const subagents = orphan.filter((i) => i.kind === 'subagents')
    expect(subagents).toHaveLength(1)
    expect(orphan[0]).toBe(subagents[0])
    const runs = subagents[0].kind === 'subagents' ? subagents[0].runs : []
    expect(runs).toHaveLength(1)
    expect(runs[0]).toMatchObject({ agentType: 'general-purpose' })
    expect(runs[0].children).toHaveLength(2)
    expect(tools(orphan).find((c) => c.id === taskId)!.children).toEqual([])

    // The first frames went out before the meta file named the call: the later
    // descriptor that names it places the file, whatever arrives after it.
    const unnamed = { subagent: 'a1', tool_use_id: null, agent_type: null }
    const named = sub(taskId)
    const late = { file: unnamed, start: 100000, end: 100100, line: JSON.stringify(
      { type: 'user', uuid: 'sa-4', isSidechain: true, message: { role: 'user', content: 'More' } }) }
    for (const [order, expected] of [
      [named.map((e, i) => (i === 0 ? { ...e, file: unnamed } : e)), named],
      [[...named, late], [...named, { ...late, file: named[0].file }]],
    ] as const) {
      const placed = buildConversation([...main, ...order], { debug: false })
      expect(placed.some((i) => i.kind === 'subagents')).toBe(false)
      expect(placed).toEqual(buildConversation([...main, ...expected], { debug: false }))
    }
  })

  it('subagent runs whose call is not loaded are one item, first', () => {
    const main = fixture('task_sdk.jsonl')
    const runs = Array.from({ length: 40 }, (_, n) =>
      lines({ subagent: `old${n}`, tool_use_id: `toolu_gone${n}`, agent_type: 'Explore' }, [
        { type: 'user', uuid: `old-${n}`, isSidechain: true, message: { role: 'user', content: `Look ${n}` } },
      ]))
    const items = buildConversation([...main, ...runs.flat()], { debug: false })
    const earlier = items.filter((i) => i.kind === 'subagents')
    expect(earlier).toHaveLength(1)
    expect(items[0]).toBe(earlier[0])
    expect(items[0].kind === 'subagents' && items[0].runs.map((r) => r.key)).toEqual(runs.map((_, n) => `subagent:old${n}`))
    expect(items.slice(1)).toEqual(buildConversation(main, { debug: false }))
  })

  it('a teammate run sits under the Agent call the agent named, also one a teammate made', () => {
    // A teammate's meta has no toolUseId: the agent sends the id of the Agent call
    // whose input.name is the teammate's name, wherever that call is.
    const agentCall = (uuid: string, id: string, name: string) => ({
      type: 'assistant', uuid,
      message: { id: `m-${uuid}`, role: 'assistant', content: [{ type: 'tool_use', id, name: 'Agent',
        input: { name, description: `Work as ${name}`, prompt: 'Go' } }] },
    })
    const main = lines(MAIN, [
      { type: 'user', uuid: 'u1', message: { role: 'user', content: 'Start the team' } },
      agentCall('a1', 'toolu_lead', 'fix-a'),
    ])
    const lead = lines({ subagent: 'afix-a-1f', tool_use_id: 'toolu_lead', agent_type: 'fix-a' }, [
      { type: 'user', uuid: 'l1', isSidechain: true, message: { role: 'user', content: 'Go' } },
      agentCall('l2', 'toolu_inner', 'review-a'),
    ])
    const inner = lines({ subagent: 'areview-a-2e', tool_use_id: 'toolu_inner', agent_type: 'review-a' }, [
      { type: 'user', uuid: 'r1', isSidechain: true, message: { role: 'user', content: 'Review it' } },
    ])
    const items = buildConversation([...main, ...inner, ...lead], { debug: false })
    expect(items.some((i) => i.kind === 'subagents')).toBe(false)
    const leadCall = tools(items).find((c) => c.id === 'toolu_lead')!
    expect(leadCall.children[0]).toMatchObject({ kind: 'user', text: 'Go' })
    const innerCall = tools(leadCall.children).find((c) => c.id === 'toolu_inner')!
    expect(innerCall.children).toHaveLength(1)
    expect(innerCall.children[0]).toMatchObject({ kind: 'user', text: 'Review it' })
  })

  it('a malformed line renders as unparsed', () => {
    const entries: ChatFrameEntry[] = [
      { file: MAIN, start: 0, end: 30, line: '{"unparsed":"{\\"type\\":\\"us"}' },
      { file: MAIN, start: 30, end: 39, line: 'not json' },
    ]
    const items = buildConversation(entries, { debug: false })
    expect(items).toMatchObject([
      { kind: 'raw', reason: 'unparsed' },
      { kind: 'raw', reason: 'unparsed', raw: 'not json' },
    ])
  })

  it('hidden types appear only in debug', () => {
    const entries = lines(MAIN, [
      { type: 'queue-operation', operation: 'enqueue', content: 'later', sessionId: 's1', timestamp: '2026-11-20T00:00:00Z' },
      { type: 'user', uuid: 'm1', isMeta: true, message: { role: 'user', content: '<system-reminder>x</system-reminder>' } },
      { type: 'api-request', id: 'r1', sessionId: 's1' },
      { type: 'user', uuid: 'u1', message: { role: 'user', content: 'hello' } },
    ])
    expect(buildConversation(entries, { debug: false })).toMatchObject([{ kind: 'user', text: 'hello' }])
    const debug = buildConversation(entries, { debug: true })
    expect(debug).toMatchObject([
      { kind: 'raw', reason: 'hidden', raw: { type: 'queue-operation' } },
      { kind: 'raw', reason: 'hidden', raw: { type: 'user', isMeta: true } },
      { kind: 'raw', reason: 'hidden', raw: { type: 'api-request' } },
      { kind: 'user', text: 'hello' },
    ])
  })

  it('dividers and the compaction summary', () => {
    const entries = lines(MAIN, [
      { type: 'system', subtype: 'turn_duration', uuid: 'd1', durationMs: 3046 },
      { type: 'system', subtype: 'compact_boundary', uuid: 'd2', content: 'Conversation compacted', level: 'info' },
      { type: 'user', uuid: 'c1', isCompactSummary: true, isVisibleInTranscriptOnly: true,
        message: { role: 'user', content: 'This session is being continued from a previous conversation.' } },
      { type: 'system', subtype: 'local_command', uuid: 'd3', content: '<local-command-stdout></local-command-stdout>',
        level: 'info', commandRun: { command: 'clear', args: '' } },
      { type: 'system', subtype: 'informational', uuid: 'd4', level: 'warning',
        content: "Claude can't use thinking from another organization" },
    ])
    expect(buildConversation(entries, { debug: false })).toMatchObject([
      { kind: 'divider', label: 'Turn took 3.0s' },
      { kind: 'divider', label: 'Conversation compacted' },
      { kind: 'summary', text: 'This session is being continued from a previous conversation.' },
      { kind: 'divider', label: '/clear' },
      { kind: 'divider', label: "Warning: Claude can't use thinking from another organization" },
    ])
  })

  it('conversationTitle returns the latest ai-title', () => {
    const entries = lines(MAIN, [
      { type: 'ai-title', aiTitle: 'First guess', sessionId: 's1' },
      { type: 'user', uuid: 'u1', message: { role: 'user', content: 'hi' } },
      { type: 'ai-title', aiTitle: 'Better title', sessionId: 's1' },
    ])
    expect(conversationTitle(entries)).toBe('Better title')
    const named = [...entries, ...lines(MAIN, [{ type: 'custom-title', customTitle: 'Mine', sessionId: 's1' }], 1000)]
    expect(conversationTitle(named)).toBe('Mine')
    expect(conversationTitle(fixture('duplicate-assistant-response.jsonl'))).toBeNull()
  })

  it('a truncated tool result keeps its length', () => {
    const entries = lines(MAIN, [
      { type: 'assistant', uuid: 'a1',
        message: { id: 'm1', role: 'assistant', content: [{ type: 'tool_use', id: 't1', name: 'Bash', input: { command: 'cat big' } }] } },
      { type: 'user', uuid: 'r1', message: { role: 'user', content: [
        { type: 'tool_result', tool_use_id: 't1', content: 'x'.repeat(32768), truncated: true, length: 51200 }] } },
    ])
    const [call] = tools(buildConversation(entries, { debug: false }))
    expect(call).toMatchObject({ name: 'Bash', summary: 'cat big', status: 'done', truncated: true })
    expect(call.result).toMatchObject({ output: { length: 51200 } })
  })

  it('recorded fixtures build without throwing', () => {
    const dir = here('./__fixtures__/')
    const names = readdirSync(dir).filter((n: string) => n.startsWith('recorded-') && n.endsWith('.jsonl'))
    expect(names.length).toBeGreaterThan(0)
    for (const name of names) {
      const entries = fixture(name)
      const notJson = entries.filter((e) => { try { JSON.parse(e.line); return false } catch { return true } })
      for (const debug of [false, true]) {
        const items = buildConversation(entries, { debug })
        const raws = items.filter((i) => i.kind === 'raw')
        expect(raws.filter((i) => i.reason === 'unparsed'), name).toHaveLength(notJson.length)
        // Every line a current Claude Code writes is a type the schemas know.
        expect(raws.filter((i) => i.reason === 'unknown').map((i) => JSON.stringify(i.raw).slice(0, 200)), name).toEqual([])
      }
    }
  })

  it("a fork point is a prompt the owner sent in a main file, by its line's uuid, as the agent cuts", () => {
    const prompt = (uuid: string, content: unknown, extra: object = {}) =>
      ({ type: 'user', uuid, message: { role: 'user', content }, ...extra })
    const main = lines(MAIN, [
      prompt('p1', 'first prompt', { promptSource: 'typed', origin: { kind: 'human' } }),
      prompt('p2', [{ type: 'text', text: 'with a picture' }, { type: 'image', source: {} }]),
      prompt('p3', '<command-name>/compact</command-name>'),
      prompt('n1', '<task-notification>\n<task-id>a</task-id>\n</task-notification>'),
      prompt('n2', 'done', { promptSource: 'system', origin: { kind: 'task-notification' } }),
      prompt('n3', [{ type: 'text', text: '[Request interrupted by user for tool use]' }]),
      prompt('n4', '<local-command-stdout>ok</local-command-stdout>'),
      prompt('n5', [{ type: 'tool_result', tool_use_id: 't', content: 'x' }, { type: 'text', text: 'and text' }]),
      prompt('n6', 'a sidechain line', { isSidechain: true }),
      prompt('n7', 'summary', { isCompactSummary: true }),
      prompt('n8', '   '),
      prompt('n9', '<bash-stdout>ok</bash-stdout><bash-stderr></bash-stderr>'),
      prompt('n10', '<bash-stderr>no</bash-stderr>'),
      { type: 'user', message: { role: 'user', content: 'no uuid' } },
    ])
    const sub = lines({ subagent: 'a1', tool_use_id: null, agent_type: 'general' }, [
      prompt('s1', 'a subagent prompt'),
    ])
    const items = buildConversation([...main, ...sub], { debug: false })
    const users = (list: ConversationItem[]): ConversationItem[] => list.flatMap((i) =>
      i.kind === 'subagents' ? i.runs.flatMap((r) => users(r.children)) : [i]).filter((i) => i.kind === 'user')
    const points = users(items).flatMap((i) => (i.kind === 'user' && i.forkAt ? [i.forkAt] : []))
    expect(points).toEqual([
      { conversation: 's1', uuid: 'p1' }, { conversation: 's1', uuid: 'p2' }, { conversation: 's1', uuid: 'p3' },
    ])
    // the bubbles without a fork point still draw
    expect(users(items).map((i) => i.kind === 'user' && i.text)).toContain('a subagent prompt')
    expect(users(items).map((i) => i.kind === 'user' && i.text)).toContain('and text')
  })
})

describe('formatDuration', () => {
  it('rounds before it splits, so no unit reads 60', () => {
    expect([999, 1200, 59_949, 59_960, 61_000, 119_600, 3_599_700].map(formatDuration))
      .toEqual(['999ms', '1.2s', '59.9s', '1m 0s', '1m 1s', '2m 0s', '60m 0s'])
  })
})
