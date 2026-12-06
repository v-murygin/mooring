import { afterEach, describe, expect, it, vi } from 'vitest'
import { useState } from 'react'
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'

import { CUT_OUTPUT, subagentRun, TURN_UPDATES } from './__fixtures__/items'
import { SessionRunningContext } from './clock'
import { ForkAtContext } from './forkAt'
import { ItemStore, type ChatItem, type ItemUpdate, type ToolItem } from './items'
import { ConversationItemView } from './render/ConversationItemView'
import { Markdown } from './render/Markdown'
import { RunSheet } from './render/RunSheet'
import { findRun, ItemsContext, RunContext } from './runs'

const mermaid = vi.hoisted(() => ({ initialize: vi.fn(), render: vi.fn() }))
vi.mock('mermaid', () => ({ default: mermaid }))
// jsdom has no layout, so the real virtualizer would draw no row of the run sheet: this one
// draws all.
vi.mock('@tanstack/react-virtual', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@tanstack/react-virtual')>()),
  useVirtualizer: (opts: { count: number; getItemKey?: (i: number) => unknown }) => ({
    getVirtualItems: () => Array.from({ length: opts.count }, (_, index) => ({
      index, key: opts.getItemKey?.(index) ?? index, start: index * 40, end: index * 40 + 40, size: 40, lane: 0,
    })),
    getTotalSize: () => opts.count * 40,
    measureElement: () => {},
  }),
}))
afterEach(cleanup)

const storeOf = (updates: ItemUpdate[]) => {
  const store = new ItemStore()
  store.apply(updates)
  return store
}
const turn = storeOf(TURN_UPDATES)
const item = (id: string, store = turn): ChatItem => store.get(id)!

const renderItems = (items: ChatItem[], store?: ItemStore) =>
  render(
    <ItemsContext.Provider value={store ?? null}>
      <div>{items.map((i) => <ConversationItemView key={i.id} item={i} />)}</div>
    </ItemsContext.Provider>,
  )

/** A fold opened the way a browser does it: the element's state, then its event. */
function open(details: HTMLDetailsElement) {
  act(() => {
    details.open = true
    fireEvent(details, new Event('toggle'))
  })
}

const tool = (id: string, name: string, kind: ToolItem['tool_kind'], extra: Partial<ToolItem> = {}): ToolItem => ({
  id, kind: 'tool', name, tool_kind: kind, title: '', status: 'done', ...extra,
})

describe('ConversationItemView, one per kind', () => {
  it('user: a right bubble with Copy', () => {
    const { container } = renderItems([item('u-1')])
    const text = container.querySelector('p')!
    expect(text.textContent).toBe('You: run the tests')
    expect(within(text).getByText('You:', { exact: false })).toHaveClass('sr-only')
    const bubble = text.parentElement!
    expect(bubble).toHaveClass('bg-bubble', 'text-bubble-foreground', 'rounded-xl', 'max-w-[85%]')
    expect(bubble.parentElement).toHaveClass('justify-end')
    expect(screen.getByRole('button', { name: 'Copy message' })).toBeInTheDocument()
  })

  it('user: an image is a word, never data', () => {
    renderItems([{ id: 'u', kind: 'user', text: 'look', images: [{ mime: 'image/png' }, { mime: 'image/jpeg' }] }])
    expect(screen.getByText('2 images')).toBeInTheDocument()
  })

  it('message: Markdown with Copy', () => {
    const { container } = renderItems([item('m-1/1')])
    expect(container.querySelector('strong')?.textContent).toBe('the suite')
    expect(screen.getByRole('button', { name: 'Copy message' })).toBeInTheDocument()
  })

  it('thinking: folded shut, and an empty one draws nothing', () => {
    const { container, unmount } = renderItems([item('m-1/0')])
    const details = container.querySelector('details')!
    expect(details.open).toBe(false)
    expect(within(details.querySelector('summary')!).getByText('Thinking')).toBeInTheDocument()
    open(details)
    expect(screen.getByText('The suite is in panel/web.')).toBeInTheDocument()
    unmount()
    expect(renderItems([{ id: 't', kind: 'thinking', text: '' }]).container.textContent).toBe('')
  })

  it('tool: a one-liner with its name and title', () => {
    const { container } = renderItems([item('toolu_grep')])
    const card = container.querySelector('details')!
    expect(card.open).toBe(false)
    const summary = within(card.querySelector('summary')!)
    expect(summary.getByText('Grep')).toBeInTheDocument()
    expect(summary.getByText('TODO')).toBeInTheDocument()
  })

  it('tool: one with no title shows its input on one line', () => {
    renderItems([tool('t1', 'Skill', 'other', { input: { skill: 'review', args: 2 } })])
    expect(screen.getByText('skill=')).toBeInTheDocument()
    expect(screen.getByText('review')).toBeInTheDocument()
  })

  it('plan: its Markdown in the card', () => {
    const { container } = renderItems([item('toolu_plan')])
    const details = container.querySelector('details')!
    expect(within(details.querySelector('summary')!).getByText('Plan')).toBeInTheDocument()
    open(details)
    expect(container.querySelectorAll('ol li')).toHaveLength(2)
  })

  it('todo: done of all on the row, the list in the card', () => {
    const { container } = renderItems([item('toolu_todo')])
    const details = container.querySelector('details')!
    expect(within(details.querySelector('summary')!).getByText('1/2')).toBeInTheDocument()
    open(details)
    expect(within(details).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      'done: Fix the test', 'in progress: Ship it',
    ])
  })

  it('subagent: its type and title, its steps, and its last steps under it', () => {
    const store = storeOf(subagentRun(5))
    const { container } = renderItems([item('toolu_task', store)], store)
    const row = container.querySelector('summary')!
    expect(within(row).getByText('Explore')).toBeInTheDocument()
    expect(within(row).getByText('Explore the repo')).toBeInTheDocument()
    expect(within(row).getByText('5 steps')).toBeInTheDocument()
    const summary = container.querySelector<HTMLElement>('[data-slot="run-summary"]')!
    expect(within(summary).getAllByRole('listitem').map((li) => li.textContent)).toEqual([
      'Read /repo/file3.tsdone', 'Read /repo/file4.tsdone', 'Read /repo/file5.tsrunning',
    ])
    expect(within(summary).getByText('+2 more steps')).toBeInTheDocument()
    expect(container.textContent).not.toContain('/repo/file1.ts')
  })

  it('notice: a divider, an error and a summary', () => {
    const { container } = renderItems([item('n-1'), item('n-3'), item('n-2')])
    expect(screen.getByRole('separator', { name: 'Conversation compacted' })).toBeInTheDocument()
    expect(screen.getByRole('separator', { name: 'API error, retry 1 of 3' })).toBeInTheDocument()
    const summary = container.querySelector('details')!
    expect(within(summary).getByText('Summarized')).toBeInTheDocument()
    renderItems([{ id: 'n-5', kind: 'notice', notice_kind: 'other', text: 'Turn took 4.2s' }])
    expect(screen.getByRole('separator', { name: 'Turn took 4.2s' })).toBeInTheDocument()
    open(summary)
    expect(screen.getByText('The owner asked for green tests.')).toBeInTheDocument()
  })
})

describe('tool views', () => {
  it('command shows its command and output', () => {
    const { container } = renderItems([item('toolu_bash')])
    open(container.querySelector('details')!)
    const card = container.querySelector<HTMLElement>('[data-slot="tool-card"]')!
    expect(within(card).getByText('npm test', { selector: 'span.whitespace-pre-wrap' })).toBeInTheDocument()
    expect(within(card).getByText('all green')).toBeInTheDocument()
    expect(within(card).getByRole('button', { name: 'Copy command' })).toBeInTheDocument()
  })

  it('a failed command shows its error under the command', () => {
    const failed = tool('t1', 'Bash', 'command', {
      status: 'error', detail: { command: 'false' }, output: { text: 'exit 1', truncated: false, is_error: true },
    })
    const { container } = renderItems([failed])
    expect(within(container.querySelector('summary')!).getByText('error')).toBeInTheDocument()
    open(container.querySelector('details')!)
    expect(screen.getByText('Error')).toBeInTheDocument()
    expect(screen.getByText('exit 1')).toBeInTheDocument()
  })

  it('edit shows changes and a unified diff', () => {
    const { container, unmount } = renderItems([item('toolu_edit')])
    open(container.querySelector('details')!)
    const card = container.querySelector<HTMLElement>('[data-slot="tool-card"]')!
    expect(within(card).getByText('+1')).toBeInTheDocument()
    expect(within(card).getByText('-1')).toBeInTheDocument()
    expect(within(card).getByText('const a = 1')).toBeInTheDocument()
    expect(within(card).getByText('const a = 2')).toBeInTheDocument()
    unmount()

    const diff = '--- a/src/b.ts\n+++ b/src/b.ts\n@@ -10,3 +10,3 @@\n keep\n-old line\n+new line\n\\ No newline at end of file\n'
    const patched = renderItems([tool('t2', 'apply_patch', 'edit', { detail: { path: 'src/b.ts', diff } })])
    open(patched.container.querySelector('details')!)
    const lines = [...patched.container.querySelectorAll('[data-slot="tool-card"] .whitespace-pre')]
    expect(lines.map((line) => line.textContent)).toEqual([
      '1010 keep', '11-removed: old line', '11+added: new line',
    ])
  })

  it('read shows the file from its first line', () => {
    const { container } = renderItems([item('toolu_read')])
    open(container.querySelector('details')!)
    expect(screen.getByText('lines 1-2')).toBeInTheDocument()
  })

  it('an MCP tool is named server/tool with the full name in title', () => {
    renderItems([item('toolu_mcp')])
    const name = screen.getByText('github/create_issue')
    expect(name).toHaveAttribute('title', 'mcp__github__create_issue')
    expect(screen.queryByText('mcp__github__create_issue')).toBeNull()
  })

  it('a tool with no view of its own shows its input and output', () => {
    const { container } = renderItems([item('toolu_grep')])
    open(container.querySelector('details')!)
    const card = container.querySelector<HTMLElement>('[data-slot="tool-card"]')!
    expect(within(card).getByText('Input')).toBeInTheDocument()
    expect(within(card).getByText('Output')).toBeInTheDocument()
    expect(within(card).getByText('src/app.ts:3')).toBeInTheDocument()
    expect(within(card).queryByRole('button', { name: 'Raw' })).toBeNull()
  })

  it('each tool kind gets its icon', () => {
    const expected = {
      command: 'square-terminal', read: 'file-text', edit: 'file-pen', search: 'search', fetch: 'globe',
      mcp: 'plug', other: 'wrench',
    } as const
    const kinds = Object.keys(expected) as (keyof typeof expected)[]
    const { container } = renderItems(kinds.map((kind, i) => tool(`t${i}`, 'X', kind)))
    const icons = [...container.querySelectorAll('summary [data-slot="row-icon"] svg')]
    expect(icons).toHaveLength(kinds.length)
    kinds.forEach((kind, i) => {
      expect(icons[i].classList.contains(`lucide-${expected[kind]}`), kind).toBe(true)
    })
  })

  it('a cut output says so', () => {
    const store = storeOf([CUT_OUTPUT])
    const { container } = renderItems([item('toolu_cat', store)])
    expect(within(container.querySelector('summary')!).getByText('truncated')).toBeInTheDocument()
    open(container.querySelector('details')!)
    expect(screen.getByText('The agent cut this at its size limit')).toBeInTheDocument()
    container.remove()

    const message = renderItems([{ id: 'm', kind: 'message', text: 'long', truncated: true }])
    expect(within(message.container).getByText('The agent cut this at its size limit')).toBeInTheDocument()
  })

  it('an expanded tool shows its card, with Raw for the input and output', () => {
    const { container } = renderItems([item('toolu_bash')])
    expect(container.querySelector('[data-slot="tool-card"]')).toBeNull()
    open(container.querySelector('details')!)
    const card = container.querySelector<HTMLElement>('[data-slot="tool-card"]')!
    expect(card).toHaveClass('rounded-lg', 'overflow-hidden')
    const header = card.firstElementChild as HTMLElement
    expect(header).toHaveClass('bg-well')
    expect(within(header).getByText('toolu_bash')).toBeInTheDocument()
    const raw = within(header).getByRole('button', { name: 'Raw' })
    expect(raw).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(raw)
    expect(raw).toHaveAttribute('aria-pressed', 'true')
    expect(within(card).getByText('Input')).toBeInTheDocument()
    expect(within(card).getByText('all green')).toBeInTheDocument()
  })

  it('a running tool row shows a spinner and says running; done says nothing', () => {
    const running = tool('t1', 'Bash', 'command', { title: 'npm test', status: 'running' })
    const { container } = renderItems([running])
    const summary = container.querySelector('summary')!
    expect(summary.querySelector('.animate-spin')).not.toBeNull()
    expect(within(summary).getByText('running')).toHaveClass('sr-only')
    container.remove()
    const done = renderItems([item('toolu_bash')]).container.querySelector('summary')!
    expect(done.querySelector('.animate-spin')).toBeNull()
    expect(within(done).queryByText('running')).toBeNull()
  })

  it('a done tool row shows its time from a second up, and a running one counts only while the session runs', () => {
    const at = (status: 'running' | 'done', started_at: string, ended_at?: string) =>
      tool('t1', 'Bash', 'command', { title: 'npm test', status, started_at, ended_at })
    const timeIn = (summary: Element) => summary.querySelector('.num')?.textContent ?? null
    const done = renderItems([at('done', '2026-11-24T10:00:00.000Z', '2026-11-24T10:00:01.200Z')])
    expect(timeIn(done.container.querySelector('summary')!)).toBe('1.2s')
    done.unmount()
    const quick = renderItems([at('done', '2026-11-24T10:00:00.000Z', '2026-11-24T10:00:00.400Z')])
    expect(timeIn(quick.container.querySelector('summary')!)).toBeNull()
    quick.unmount()

    vi.useFakeTimers()
    try {
      vi.setSystemTime(new Date('2026-11-24T10:00:04.500Z'))
      const row = at('running', '2026-11-24T10:00:00.000Z')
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
})

describe('runs and forks', () => {
  it('a subagent opens its children in the run sheet', () => {
    const store = storeOf(subagentRun(12))
    function Chat() {
      const [runId, setRunId] = useState<string | null>(null)
      return (
        <ItemsContext.Provider value={store}>
          <RunContext.Provider value={setRunId}>
            <ConversationItemView item={store.get('toolu_task')!} />
            <RunSheet run={runId === null ? null : findRun(store, runId)} onClose={() => setRunId(null)} />
          </RunContext.Provider>
        </ItemsContext.Provider>
      )
    }
    const { container } = render(<Chat />)
    const summary = container.querySelector<HTMLElement>('[data-slot="run-summary"]')!
    fireEvent.click(within(summary).getByRole('button', { name: 'Show full run' }))
    const sheet = screen.getByRole('dialog')
    expect(within(sheet).getByRole('heading')).toHaveTextContent('Explore Explore the repo')
    expect(within(sheet).getByText('Explore - 12 steps')).toBeInTheDocument()
    const list = within(sheet).getByRole('region', { name: 'Subagent run' })
    expect(within(list).getByText('/repo/file1.ts')).toBeInTheDocument()
    expect(within(list).getByText('/repo/file12.ts')).toBeInTheDocument()
    fireEvent.click(within(sheet).getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('an attachment notice inside a run shows only in debug', () => {
    const store = storeOf([...subagentRun(1),
      { op: 'started', id: 'n-in', kind: 'notice', notice_kind: 'attachment', parent: 'toolu_task', text: 'file inner.md' },
      { op: 'started', id: 't-in', kind: 'thinking', parent: 'toolu_task', text: '' }])
    const sheet = (debug: boolean) => (
      <ItemsContext.Provider value={store}>
        <RunSheet run={findRun(store, 'toolu_task')} debug={debug} onClose={() => {}} />
      </ItemsContext.Provider>
    )
    const { rerender } = render(sheet(false))
    expect(screen.queryByText('file inner.md')).toBeNull()
    expect(screen.getByRole('region', { name: 'Subagent run' }).querySelectorAll('[data-index]')).toHaveLength(1)
    rerender(sheet(true))
    expect(screen.getByText('file inner.md')).toBeInTheDocument()
    expect([...screen.getByRole('region', { name: 'Subagent run' }).querySelectorAll('summary')].map((s) => s.textContent)).toContain('notice - n-in')
    // The empty thinking item is no row, in debug too.
    expect(screen.getByRole('region', { name: 'Subagent run' }).querySelectorAll('[data-index]')).toHaveLength(2)
  })

  it("Fork from here hands over the prompt's fork_at", () => {
    const fork = vi.fn()
    render(<ForkAtContext.Provider value={{ fork }}><ConversationItemView item={item('u-1')} /></ForkAtContext.Provider>)
    fireEvent.click(screen.getByRole('button', { name: 'Fork from here' }))
    expect(fork).toHaveBeenCalledWith('u-1')
  })

  it('no fork key without fork_at', () => {
    const { unmount } = render(
      <ForkAtContext.Provider value={{ fork: vi.fn() }}>
        <ConversationItemView item={{ id: 'u-2', kind: 'user', text: 'a task notification' }} />
      </ForkAtContext.Provider>,
    )
    expect(screen.queryByRole('button', { name: 'Fork from here' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Copy message' })).toBeInTheDocument()
    unmount()
    // Nor in a chat that cannot fork.
    render(<ConversationItemView item={item('u-1')} />)
    expect(screen.queryByRole('button', { name: 'Fork from here' })).toBeNull()
  })
})

describe('Markdown', () => {
  it('renders a GFM table and a highlighted code block', () => {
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

  it('renders no raw HTML', () => {
    const { container } = render(<Markdown text={'<b>bold</b> <img src="x" onerror="alert(1)">'} />)
    expect(container.querySelector('b')).toBeNull()
    expect(container.querySelector('img')).toBeNull()
  })
})
