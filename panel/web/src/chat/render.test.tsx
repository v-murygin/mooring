/// <reference types="node" />
import { describe, expect, it, vi } from 'vitest'
import { readFileSync } from 'node:fs'
import { fileURLToPath } from 'node:url'
import { act, fireEvent, render, screen, within } from '@testing-library/react'
import { buildConversation, type ChatFrameEntry, type ConversationItem, type FileDescriptor } from './model'
import { entriesFromJsonl } from './__fixtures__/load'
import { SessionRunningContext } from './clock'
import { ConversationItemView } from './render/ConversationItemView'
import { Markdown } from './render/Markdown'

const mermaid = vi.hoisted(() => ({ initialize: vi.fn(), render: vi.fn() }))
vi.mock('mermaid', () => ({ default: mermaid }))

// jsdom replaces the global `URL`, and node:fs refuses its objects: read through a path.
const here = (relative: string) => fileURLToPath(new URL(relative, import.meta.url).href)
const MAIN = { main: 's1' } as const
const fixture = (name: string) =>
  entriesFromJsonl(readFileSync(here(`./__fixtures__/${name}`), 'utf8'), MAIN)

const renderItems = (items: ConversationItem[]) =>
  render(<div>{items.map((item) => <ConversationItemView key={item.key} item={item} />)}</div>)

describe('ConversationItemView', () => {
  it('renders Happy fixtures without an error row', () => {
    const prompts: Record<string, RegExp> = {
      'task_sdk.jsonl': /^Show me a sample of using Task tool/,
      '1-continue-run-ls-tool.jsonl': /^say lol$/,
      'duplicate-assistant-response.jsonl': /^Say lol$/,
    }
    for (const [name, prompt] of Object.entries(prompts)) {
      const { container, unmount } = renderItems(buildConversation(fixture(name), { debug: true }))
      expect(container.textContent).not.toMatch(/x-error|failed to parse/i)
      expect(screen.getAllByText(prompt)).toHaveLength(1)
      unmount()
    }
  })

  it('a raw item is a closed details element', () => {
    const { container } = renderItems([{ kind: 'raw', key: 'r', reason: 'unknown', raw: { type: 'brand-new', n: 1 } }])
    const details = container.querySelector('details')
    expect(details).not.toBeNull()
    expect(details!.hasAttribute('open')).toBe(false)
    expect(within(details!.querySelector('summary')!).getByText(/brand-new/)).toBeInTheDocument()
  })

  it('a tool call is a one-liner with its key argument', () => {
    const items = buildConversation(fixture('1-continue-run-ls-tool.jsonl'), { debug: false })
    const withCall = items.find((i) => i.kind === 'assistant' && i.blocks.some((b) => b.type === 'tool'))!
    const { container } = renderItems([withCall])
    const card = container.querySelector('details')!
    expect(card.hasAttribute('open')).toBe(false)
    const summary = within(card.querySelector('summary')!)
    expect(summary.getByText('LS')).toBeInTheDocument()
    expect(summary.getByText('/Users/kirilldubovitskiy/projects/happy/handy-cli/notes/test-project')).toBeInTheDocument()
  })

  it('Markdown renders a GFM table and a highlighted code block', () => {
    const text = '| a | b |\n|---|---|\n| 1 | 2 |\n\n```ts\nconst x: number = 1\n```\n\n[site](https://example.com)'
    const { container } = render(<Markdown text={text} />)
    expect(container.querySelector('table')).not.toBeNull()
    const code = container.querySelector('code.language-ts')
    expect(code).not.toBeNull()
    expect(code!.querySelector('span.token')).not.toBeNull()
    const link = screen.getByRole('link', { name: 'site' })
    expect(link).toHaveAttribute('target', '_blank')
    expect(link).toHaveAttribute('rel', 'noreferrer')
  })

  it('a code block has a Copy code key that copies the code and then says Copied', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
    try {
      const { container } = render(<Markdown text={'```ts\nconst x = 1\n```'} />)
      const key = within(container).getByRole('button', { name: 'Copy code' })
      await act(async () => { fireEvent.click(key) })
      expect(writeText).toHaveBeenCalledWith('const x = 1')
      expect(within(container).getByRole('button', { name: 'Copied' })).toBeInTheDocument()
    } finally {
      vi.unstubAllGlobals()
    }
  })

  it('a mermaid fence renders a diagram card, other fences stay code', async () => {
    mermaid.render.mockResolvedValue({ svg: '<svg><text>Start</text></svg>' })
    const text = '```mermaid\ngraph TD; Start-->End\n```\n\n```ts\nconst y = 2\n```'
    const { container } = render(<Markdown text={text} />)
    const card = await within(container).findByRole('img', { name: 'Diagram' })
    expect(card.querySelector('svg text')?.textContent).toBe('Start')
    expect(mermaid.render).toHaveBeenCalledWith(expect.any(String), 'graph TD; Start-->End')
    expect(container.querySelector('code.language-mermaid')).toBeNull()
    expect(container.querySelector('code.language-ts')).not.toBeNull()
    fireEvent.click(within(container).getByRole('button', { name: 'Show source' }))
    expect(container.querySelector('code.language-mermaid')?.textContent).toBe('graph TD; Start-->End')
  })

  it('Markdown renders no raw HTML', () => {
    const { container } = render(<Markdown text={'<b>bold</b> <img src="x" onerror="alert(1)">'} />)
    expect(container.querySelector('b')).toBeNull()
    expect(container.querySelector('img')).toBeNull()
  })

  it('a running tool call says running', () => {
    const all = fixture('1-continue-run-ls-tool.jsonl')
    const resultAt = all.findIndex((e) => e.line.includes('"tool_result"'))
    const items = buildConversation(all.slice(0, resultAt), { debug: false })
    renderItems(items)
    expect(screen.getByText('running')).toBeInTheDocument()
  })

  it('a truncated result says truncated with its size', () => {
    const item: ConversationItem = {
      kind: 'assistant', key: 'a', blocks: [{ type: 'tool', call: {
        id: 't1', name: 'Bash', summary: 'cat big', input: { command: 'cat big' }, status: 'done', truncated: true,
        result: { output: { type: 'tool_result', tool_use_id: 't1', content: 'x', truncated: true, length: 51200 } },
        children: [],
      } }],
    }
    renderItems([item])
    expect(screen.getByText('truncated (51200 characters)')).toBeInTheDocument()
  })

  const call = (id: string, name: string): ConversationItem => ({
    kind: 'assistant', key: `a-${id}`, blocks: [{ type: 'tool', call: {
      id, name, summary: '', input: {}, status: 'done', truncated: false, result: null, children: [],
    } }],
  })

  it('each known tool gets its icon and unknown tools get the wrench', () => {
    const expected: Record<string, string> = {
      Bash: 'square-terminal', Read: 'file-text', Edit: 'file-pen', Write: 'file-pen', MultiEdit: 'file-pen',
      Grep: 'search', Glob: 'search', Task: 'bot', Agent: 'bot', TodoWrite: 'list-checks', WebFetch: 'globe',
      WebSearch: 'globe', mcp__github__create_issue: 'plug', AskUserQuestion: 'message-circle-question-mark',
      SomethingNew: 'wrench',
    }
    const names = Object.keys(expected)
    const { container } = renderItems(names.map((name, i) => call(`t${i}`, name)))
    const icons = [...container.querySelectorAll('summary [data-slot="row-icon"] svg')]
    expect(icons).toHaveLength(names.length)
    names.forEach((name, i) => {
      expect(icons[i].classList.contains(`lucide-${expected[name]}`), name).toBe(true)
    })
  })

  it('an MCP tool name is shortened with the full name in title', () => {
    renderItems([call('t1', 'mcp__claude_ai_Claude_Docs__batch')])
    const name = screen.getByText('claude_ai_Claude_Docs/batch')
    expect(name).toHaveAttribute('title', 'mcp__claude_ai_Claude_Docs__batch')
    expect(screen.queryByText('mcp__claude_ai_Claude_Docs__batch')).toBeNull()
  })

  it('a user prompt is a right bubble', () => {
    const { container } = renderItems([{ kind: 'user', key: 'u', text: 'ship it' }])
    const text = container.querySelector('p')!
    expect(text.textContent).toBe('You: ship it')
    expect(within(text).getByText('You:', { exact: false })).toHaveClass('sr-only')
    const bubble = text.parentElement!
    expect(bubble).toHaveClass('bg-bubble', 'text-bubble-foreground', 'rounded-xl', 'max-w-[85%]')
    expect(bubble.parentElement).toHaveClass('justify-end')
  })

  const bash = (status: 'running' | 'done'): ConversationItem => ({
    kind: 'assistant', key: `a-${status}`, blocks: [{ type: 'tool', call: {
      id: 'toolu_1', name: 'Bash', summary: 'npm test', input: { command: 'npm test' }, status, truncated: false,
      result: status === 'done'
        ? { output: { type: 'tool_result', tool_use_id: 'toolu_1', content: 'ok' }, toolUseResult: { stdout: 'all green' } }
        : null,
      children: [],
    } }],
  })

  it('a running tool row shows a spinner and says running', () => {
    const { container } = renderItems([bash('running')])
    const summary = container.querySelector('summary')!
    expect(summary.querySelector('.animate-spin')).not.toBeNull()
    expect(within(summary).getByText('running')).toHaveClass('sr-only')
    expect(within(summary).getByText('Bash')).toBeInTheDocument()
    expect(within(summary).getByText('npm test')).toBeInTheDocument()

    // Done says nothing at all.
    const done = renderItems([bash('done')]).container.querySelector('summary')!
    expect(done.querySelector('.animate-spin')).toBeNull()
    expect(within(done).queryByText('running')).toBeNull()
  })

  const timed = (status: 'running' | 'done', startedAt: string, endedAt?: string): ConversationItem => {
    const item = bash(status)
    if (item.kind !== 'assistant' || item.blocks[0].type !== 'tool') throw new Error('not a tool row')
    return { ...item, blocks: [{ type: 'tool', call: { ...item.blocks[0].call, startedAt, endedAt } }] }
  }
  const timeIn = (summary: Element) => summary.querySelector('.num')?.textContent ?? null

  it("a done tool row shows its time from a second up, and a running one counts only while the session runs", () => {
    const done = renderItems([timed('done', '2026-11-24T10:00:00.000Z', '2026-11-24T10:00:01.200Z')])
    expect(timeIn(done.container.querySelector('summary')!)).toBe('1.2s')
    done.unmount()
    const quick = renderItems([timed('done', '2026-11-24T10:00:00.000Z', '2026-11-24T10:00:00.400Z')])
    expect(timeIn(quick.container.querySelector('summary')!)).toBeNull()
    quick.unmount()

    vi.useFakeTimers()
    try {
      vi.setSystemTime(new Date('2026-11-24T10:00:04.500Z'))
      const row = timed('running', '2026-11-24T10:00:00.000Z')
      const tree = (running: boolean) => (
        <SessionRunningContext.Provider value={running}><ConversationItemView item={row} /></SessionRunningContext.Provider>
      )
      const { container, rerender } = render(tree(true))
      const summary = container.querySelector('summary')!
      expect(timeIn(summary)).toBe('4s')
      act(() => { vi.advanceTimersByTime(66_000) })
      expect(timeIn(summary)).toBe('1m 10s')
      // Idle or ended: a call with no result is not counted up for ever.
      rerender(tree(false))
      expect(timeIn(summary)).toBeNull()
      expect(within(summary).getByText('running')).toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })

  it('an expanded tool shows its card', () => {
    const { container } = renderItems([bash('done')])
    expect(container.querySelector('[data-slot="tool-card"]')).toBeNull()
    const details = container.querySelector('details')!
    details.open = true
    fireEvent(details, new Event('toggle'))
    const card = container.querySelector<HTMLElement>('[data-slot="tool-card"]')!
    expect(card).toHaveClass('rounded-lg', 'overflow-hidden')
    const header = card.firstElementChild as HTMLElement
    expect(header).toHaveClass('bg-well')
    expect(within(header).getByText('toolu_1')).toBeInTheDocument()
    const raw = within(header).getByRole('button', { name: 'Raw' })
    expect(raw).toHaveAttribute('aria-pressed', 'false')
    expect(within(card).getByText('all green')).toBeInTheDocument()
    fireEvent.click(raw)
    expect(raw).toHaveAttribute('aria-pressed', 'true')
    expect(within(card).getByText('Input')).toBeInTheDocument()
  })

  it('a Task row shows its last 3 steps with their status and +N more, never the run itself', () => {
    let start = 0
    const at = (file: FileDescriptor, objects: unknown[]): ChatFrameEntry[] => objects.map((o) => {
      const line = JSON.stringify(o)
      const entry = { file, start, end: start + line.length + 1, line }
      start = entry.end
      return entry
    })
    const use = (uuid: string, id: string, name: string, input: unknown) => ({
      type: 'assistant', uuid, message: { id: `m-${uuid}`, role: 'assistant', content: [{ type: 'tool_use', id, name, input }] },
    })
    const result = (uuid: string, id: string, isError: boolean) => ({
      type: 'user', uuid, message: { role: 'user', content: [{ type: 'tool_result', tool_use_id: id, content: 'x', is_error: isError }] },
    })
    const sub: unknown[] = [{ type: 'user', uuid: 's0', message: { role: 'user', content: 'Read the files' } }]
    for (let n = 1; n <= 5; n++) {
      sub.push(use(`s${n}`, `toolu_r${n}`, 'Read', { file_path: `/repo/file${n}.ts` }))
      if (n < 5) sub.push(result(`s${n}r`, `toolu_r${n}`, n === 4))
    }
    const items = buildConversation([
      ...at(MAIN, [use('t0', 'toolu_task', 'Task', { description: 'Explore the repo', prompt: 'Read the files' })]),
      ...at({ subagent: 'a1', tool_use_id: 'toolu_task', agent_type: 'Explore' }, sub),
    ], { debug: false })
    expect(items).toHaveLength(1)
    const { container } = renderItems(items)
    const row = container.querySelector('summary')!
    expect(within(row).getByText('5 steps')).toBeInTheDocument()
    const summary = container.querySelector<HTMLElement>('[data-slot="run-summary"]')!
    const steps = within(summary).getAllByRole('listitem')
    expect(steps.map((li) => li.textContent)).toEqual([
      'Read /repo/file3.tsdone', 'Read /repo/file4.tserror', 'Read /repo/file5.tsrunning',
    ])
    expect(within(summary).getByText('+2 more steps')).toBeInTheDocument()
    expect(container.textContent).not.toContain('/repo/file1.ts')
    // Opening the Task card shows the call, not the run.
    const details = container.querySelector('details')!
    details.open = true
    fireEvent(details, new Event('toggle'))
    expect(container.querySelector('[data-slot="tool-card"]')).not.toBeNull()
    expect(container.textContent).not.toContain('/repo/file1.ts')
  })
})
