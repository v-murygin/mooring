import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'

import { subagentRun, TURN_UPDATES } from '@/chat/__fixtures__/items'
import { COMMON_FIELDS, ItemStore, KIND_FIELDS, type ItemUpdate } from '@/chat/items'
import type { ChatFrame, SessionSocket } from '@/lib/sessionSocket'

// jsdom has no layout, so the real virtualizer would draw nothing. This one
// hands back every item and records what it was asked for.
const { virtualizerCalls, paints, windowed } = vi.hoisted(() => ({
  virtualizerCalls: [] as Array<{ count: number; measureElement?: unknown }>,
  // The rows drawn, as the indexes the virtualizer would keep mounted; null draws all.
  windowed: { from: null as number | null },
  // Animation frames, run only when a test says the browser painted.
  paints: [] as Array<() => void>,
}))
vi.mock('@tanstack/react-virtual', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@tanstack/react-virtual')>()),
  useVirtualizer: (opts: { count: number; measureElement?: unknown; getItemKey?: (i: number) => unknown }) => {
    virtualizerCalls.push(opts)
    const items = Array.from({ length: opts.count }, (_, index) => ({
      index, key: opts.getItemKey?.(index) ?? index, start: index * 40, end: index * 40 + 40, size: 40, lane: 0,
    })).filter((row) => windowed.from === null || row.index >= windowed.from)
    return {
      getVirtualItems: () => items,
      getTotalSize: () => opts.count * 40,
      measureElement: () => {},
      itemSizeCache: { get: () => 40 },
    }
  },
}))

import { ChatView } from './ChatView'

/** A SessionSocket with only the chat half live. */
function fakeSocket(opts: { connection?: 'open' | 'closed'; online?: boolean } = {}) {
  const chat = new Set<(f: ChatFrame) => void>()
  const errors = new Set<() => void>()
  const state = { since: (() => ({})) as () => Record<string, number> }
  const resumes: Record<string, number>[] = []
  const socket = {
    onChat: (cb: (f: ChatFrame) => void) => { chat.add(cb); return () => { chat.delete(cb) } },
    onChatReattach: () => () => {},
    onChatError: (cb: () => void) => { errors.add(cb); return () => { errors.delete(cb) } },
    setChatSince: (fn: () => Record<string, number>) => { state.since = fn },
    resumeChat: (since: Record<string, number>) => { resumes.push(since) },
    onConnection: (cb: (c: 'open' | 'closed') => void) => { cb(opts.connection ?? 'open'); return () => {} },
    onAgent: (cb: (online: boolean) => void) => { cb(opts.online ?? true); return () => {} },
  } as unknown as SessionSocket
  function receive(frame: ChatFrame) {
    act(() => { for (const cb of [...chat]) cb(frame) })
  }
  function deliver(frame: ChatFrame) {
    receive(frame)
    paint()
  }
  /** Updates in one frame, the replay done, painted. */
  const push = (items: ItemUpdate[], extra: Partial<ChatFrame> = {}) =>
    deliver({ t: 'chat', items, replay_done: true, ...extra })
  const refuse = () => { act(() => { for (const cb of [...errors]) cb() }) }
  return { socket, push, deliver, receive, refuse, state, resumes }
}

function paint() {
  act(() => { for (const cb of paints.splice(0)) cb() })
}

const user = (id: string, text: string): ItemUpdate => ({ op: 'started', id, kind: 'user', text })
const reply = (id: string, text: string): ItemUpdate => ({ op: 'started', id, kind: 'message', text })
const bash = (id: string, command: string): ItemUpdate => ({
  op: 'started', id, kind: 'tool', name: 'Bash', tool_kind: 'command', title: command,
  input: { command }, detail: { command }, status: 'running',
})
/** jsdom has no layout: the box's geometry is the test's. */
function geometry(box: HTMLElement, at: { height: number; top: number }) {
  Object.defineProperty(box, 'scrollHeight', { get: () => at.height })
  Object.defineProperty(box, 'clientHeight', { get: () => 300 })
  Object.defineProperty(box, 'scrollTop', { get: () => at.top, set: (v: number) => { at.top = v } })
}
/** A fold opened or closed the way a browser does it: the element's state, then its event. */
function setOpen(details: HTMLDetailsElement, open: boolean) {
  act(() => {
    details.open = open
    fireEvent(details, new Event('toggle'))
  })
}

beforeEach(() => {
  virtualizerCalls.length = 0
  windowed.from = null
  paints.length = 0
  vi.stubGlobal('requestAnimationFrame', (cb: FrameRequestCallback) => paints.push(() => cb(0)))
  vi.stubGlobal('cancelAnimationFrame', () => {})
  // Node's own `localStorage` global shadows jsdom's and is unusable here.
  const store = new Map<string, string>()
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => { store.set(k, v) },
    removeItem: (k: string) => { store.delete(k) },
  })
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.restoreAllMocks()
})

describe('ChatView', () => {
  it('says the window is reconnecting when the socket is closed', () => {
    const { socket } = fakeSocket({ connection: 'closed' })
    render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    expect(screen.getByText('disconnected - the session keeps going; this window is reconnecting')).toBeInTheDocument()
  })

  it('says the Mac is offline when the agent is, instead of an empty conversation', () => {
    const { socket } = fakeSocket({ online: false })
    render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    expect(screen.getByText('The conversation shows when the Mac is back')).toBeInTheDocument()
    expect(screen.queryByText('No conversation yet')).toBeNull()
  })

  it('the list is virtualized', () => {
    const { socket, push } = fakeSocket()
    const { container } = render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    push([user('u1', 'first'), reply('a1', 'second'), user('u2', 'third')])
    const rows = container.querySelectorAll('[data-index]')
    expect(rows).toHaveLength(3)
    const lastCall = virtualizerCalls.at(-1)!
    expect(lastCall.count).toBe(3)
    expect(typeof lastCall.measureElement).toBe('function')
  })

  it('follows the end only while the reader is at the end', () => {
    const { socket, push } = fakeSocket()
    render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    const box = screen.getByRole('region', { name: 'Conversation' })
    const at = { height: 1000, top: 0 }
    geometry(box, at)

    push([user('u1', 'one')])
    expect(at.top).toBe(1000)
    at.height = 1400
    push([user('u2', 'two')])
    expect(at.top).toBe(1400)

    // The reader scrolls up: new items no longer move the box.
    at.top = 200
    fireEvent.scroll(box)
    at.height = 1800
    push([user('u3', 'three')])
    expect(at.top).toBe(200)

    // Back at the end, it follows again.
    at.top = 1800 - 300
    fireEvent.scroll(box)
    at.height = 2200
    push([user('u4', 'four')])
    expect(at.top).toBe(2200)
  })

  it('jump to latest shows after scrolling up and re-pins on press', () => {
    const { socket, push } = fakeSocket()
    render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    const box = screen.getByRole('region', { name: 'Conversation' })
    const at = { height: 1000, top: 0 }
    geometry(box, at)
    const jump = () => screen.queryByRole('button', { name: 'Jump to latest' })

    push([user('u1', 'one')])
    expect(at.top).toBe(1000)
    expect(jump()).toBeNull()

    at.top = 200
    fireEvent.scroll(box)
    expect(jump()).not.toBeNull()
    at.height = 1400
    push([user('u2', 'two')])
    expect(at.top).toBe(200)

    fireEvent.click(jump()!)
    expect(at.top).toBe(1400)
    expect(jump()).toBeNull()
    expect(document.activeElement).toBe(box)
    at.height = 1800
    push([user('u3', 'three')])
    expect(at.top).toBe(1800)
  })

  it('renders frames as chat items, and resumes from the last since', () => {
    const { socket, push, state, resumes } = fakeSocket()
    render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    // It asks for the stream on mount, from an empty since.
    expect(resumes).toEqual([{}])
    push(TURN_UPDATES, { since: { 'main:s1': 900 } })
    expect(screen.getByText('run the tests')).toBeInTheDocument()
    expect(screen.getByText('the suite')).toBeInTheDocument()
    expect(screen.getByText('Grep')).toBeInTheDocument()
    expect(screen.queryByText('No conversation yet')).toBeNull()
    // The socket reads the view's own since for its next chat-resume.
    expect(state.since()).toEqual({ 'main:s1': 900 })
  })

  it("a subagent's steps stay inside its row", () => {
    const { socket, push } = fakeSocket()
    const { container } = render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    push([user('u1', 'look around'), ...subagentRun(4)])
    expect(container.querySelectorAll('[data-index]')).toHaveLength(2)
    expect(screen.getByText('4 steps')).toBeInTheDocument()
  })

  it('the debug toggle shows each item as JSON', () => {
    const { socket, push } = fakeSocket()
    const { container, unmount } = render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    push([user('u1', 'visible'), bash('toolu_1', 'ls -la'),
      { op: 'started', id: 'n1', kind: 'notice', notice_kind: 'attachment', text: 'file notes.md' }])
    expect(screen.getByText('visible')).toBeInTheDocument()
    // An attachment notice is context, not conversation: only in debug.
    expect(screen.queryByText('file notes.md')).toBeNull()
    const toggle = screen.getByRole('button', { name: 'Debug' })
    expect(toggle).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText('file notes.md')).toBeInTheDocument()

    const json = [...container.querySelectorAll<HTMLDetailsElement>('details')]
      .find((d) => d.querySelector('summary')?.textContent === 'tool - toolu_1')!
    setOpen(json, true)
    const shown = JSON.parse(json.querySelector('pre')!.textContent!)
    expect(shown).toMatchObject({ id: 'toolu_1', kind: 'tool', detail: { command: 'ls -la' } })
    // Only the item's own fields, never a line of the agent's own format.
    const fields = new Set<string>(['id', 'kind', ...COMMON_FIELDS, ...KIND_FIELDS.tool])
    expect(Object.keys(shown).filter((key) => !fields.has(key))).toEqual([])
    unmount()

    // Remembered for the next view.
    const again = fakeSocket()
    render(<ChatView socket={again.socket} origin="platform" onTitle={() => {}} />)
    // The row with Debug shows once there is a chat.
    expect(screen.queryByRole('button', { name: 'Debug' })).toBeNull()
    again.push([user('u2', 'again')])
    expect(screen.getByRole('button', { name: 'Debug' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('an empty thinking item is no row, and the same divider twice in a row is one', () => {
    const { socket, push } = fakeSocket()
    const { container } = render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    push([
      user('u1', 'hi'),
      { op: 'started', id: 'm1/0', kind: 'thinking', text: '' },
      { op: 'started', id: 'd1', kind: 'notice', notice_kind: 'divider', text: '/clear' },
      { op: 'started', id: 'd2', kind: 'notice', notice_kind: 'divider', text: '/clear' },
    ])
    expect(container.querySelectorAll('[data-index]')).toHaveLength(2)
    expect(screen.getAllByText('/clear')).toHaveLength(1)
  })

  it('the run sheet hides attachment notices outside debug and shows each row as JSON in debug', () => {
    const { socket, push } = fakeSocket()
    const { container } = render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    push([...subagentRun(1),
      { op: 'started', id: 'n-in', kind: 'notice', notice_kind: 'attachment', parent: 'toolu_task', text: 'file inner.md' }])
    const openSheet = () => fireEvent.click(within(container.querySelector<HTMLElement>('[data-slot="run-summary"]')!)
      .getByRole('button', { name: 'Show full run' }))
    openSheet()
    let list = within(screen.getByRole('dialog')).getByRole('region', { name: 'Subagent run' })
    expect(within(list).queryByText('file inner.md')).toBeNull()
    expect([...list.querySelectorAll('summary')].map((s) => s.textContent)).not.toContain('tool - toolu_task-r1')
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Close' }))

    fireEvent.click(screen.getByRole('button', { name: 'Debug' }))
    openSheet()
    list = within(screen.getByRole('dialog')).getByRole('region', { name: 'Subagent run' })
    expect(within(list).getByText('file inner.md')).toBeInTheDocument()
    expect([...list.querySelectorAll('summary')].map((s) => s.textContent)).toContain('tool - toolu_task-r1')
  })

  it('frames arriving together cause one rebuild, and the view is the same', () => {
    const top = vi.spyOn(ItemStore.prototype, 'top')
    const updates = Array.from({ length: 50 }, (_, i) => user(`u${i}`, `message ${i}`))
    const batched = fakeSocket()
    const { container } = render(<ChatView socket={batched.socket} origin="platform" onTitle={() => {}} />)
    const before = top.mock.calls.length
    for (const update of updates) batched.receive({ t: 'chat', items: [update] })
    expect(top.mock.calls.length).toBe(before)             // nothing drawn before the paint
    paint()
    expect(top.mock.calls.length).toBe(before + 1)
    const drawn = container.textContent
    cleanup()

    const single = fakeSocket()
    const again = render(<ChatView socket={single.socket} origin="platform" onTitle={() => {}} />)
    single.push(updates)
    expect(again.container.textContent).toBe(drawn)
    expect(drawn).toContain('message 49')
  })

  it('draws the conversation in a hidden tab, where no frame is painted', () => {
    // A draw that waits for a paint would leave a hidden tab on "Loading conversation".
    // Only the timeouts are faked: the animation frames stay the stub's, which runs none
    // until `paint()`.
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    try {
      const fake = fakeSocket()
      render(<ChatView socket={fake.socket} origin="platform" onTitle={() => {}} />)
      fake.receive({ t: 'chat', items: [user('u1', 'hidden hello')], replay_done: true })
      expect(screen.getByText('Loading conversation…')).toBeInTheDocument()
      act(() => { vi.advanceTimersByTime(250) })
      expect(screen.getByText('hidden hello')).toBeInTheDocument()
      expect(screen.queryByText('No conversation yet')).toBeNull()
      paint()                                         // the late paint draws nothing twice
    } finally {
      vi.useRealTimers()
    }
  })

  it('a refused resume says so until a frame arrives', () => {
    const { socket, push, refuse } = fakeSocket()
    render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    const note = 'This window can no longer follow the conversation - reload the page'
    expect(screen.queryByText(note)).toBeNull()
    refuse()
    expect(screen.getByText(note)).toBeInTheDocument()
    push([user('u1', 'hi')])
    expect(screen.queryByText(note)).toBeNull()
  })

  it('a refused resume ends Loading conversation', () => {
    const { socket, refuse } = fakeSocket()
    render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    expect(screen.getByText('Loading conversation…')).toBeInTheDocument()
    refuse()
    expect(screen.queryByText('Loading conversation…')).toBeNull()
    expect(screen.getByText('No conversation yet')).toBeInTheDocument()
  })

  it('title from facts reaches onTitle', () => {
    const onTitle = vi.fn()
    const { socket, push } = fakeSocket()
    render(<ChatView socket={socket} origin="platform" onTitle={onTitle} />)
    push([user('u1', 'hi')], { facts: { title: 'Fix the build', model: 'claude-opus-5-5' } })
    expect(onTitle).toHaveBeenLastCalledWith('Fix the build')
    push([reply('a1', 'on it')])
    push([], { facts: { context_tokens: 100 } })
    expect(onTitle).toHaveBeenCalledTimes(1)
    push([], { facts: { title: 'Fix the flaky build' } })
    expect(onTitle).toHaveBeenLastCalledWith('Fix the flaky build')
    expect(onTitle).toHaveBeenCalledTimes(2)
  })

  it('external sessions show the read-only note', () => {
    const { socket } = fakeSocket()
    const { container, unmount } = render(<ChatView socket={socket} origin="external" onTitle={() => {}} />)
    const note = [...container.querySelectorAll('p')].find((p) => p.textContent?.startsWith('Started outside'))
    expect(note?.textContent).toBe(
      'Started outside the platform - read-only. Use Continue in panel to type here.')
    unmount()

    const platform = fakeSocket()
    render(<ChatView socket={platform.socket} origin="platform" onTitle={() => {}} />)
    expect(screen.queryByText(/Started outside the platform/)).toBeNull()
  })

  it('loading until replay_done', () => {
    const { socket, deliver } = fakeSocket()
    render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    expect(screen.getByRole('status')).toHaveTextContent('Loading conversation…')
    // A replay frame that holds nothing yet: still loading.
    deliver({ t: 'chat', items: [], since: { 'main:s1': 0 } })
    expect(screen.getByRole('status')).toHaveTextContent('Loading conversation…')
    expect(screen.queryByText('No conversation yet')).toBeNull()
    deliver({ t: 'chat', items: [], replay_done: true })
    expect(screen.getByText('No conversation yet')).toBeInTheDocument()
    expect(screen.queryByText('Loading conversation…')).toBeNull()
  })

  it('a new socket loads again', () => {
    const first = fakeSocket()
    const view = render(<ChatView socket={first.socket} origin="platform" onTitle={() => {}} />)
    first.push([])
    expect(screen.getByText('No conversation yet')).toBeInTheDocument()
    const second = fakeSocket()
    view.rerender(<ChatView socket={second.socket} origin="platform" onTitle={() => {}} />)
    expect(screen.getByText('Loading conversation…')).toBeInTheDocument()
  })

  it('the full run opens in the run sheet, with its own list', () => {
    const { socket, push } = fakeSocket()
    const { container } = render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    push([user('u0', 'look around'), ...subagentRun(12)])
    const summary = container.querySelector<HTMLElement>('[data-slot="run-summary"]')!
    expect(within(summary).getAllByRole('listitem')).toHaveLength(3)
    expect(screen.queryByText('/repo/file1.ts')).toBeNull()
    fireEvent.click(within(summary).getByRole('button', { name: 'Show full run' }))
    const sheet = screen.getByRole('dialog')
    expect(within(sheet).getByRole('heading')).toHaveTextContent('Explore Explore the repo')
    expect(within(sheet).getByText('Explore - 12 steps')).toBeInTheDocument()
    const list = within(sheet).getByRole('region', { name: 'Subagent run' })
    expect(within(list).getByText('/repo/file1.ts')).toBeInTheDocument()
    // The sheet's list is its own virtualized one.
    expect(virtualizerCalls.at(-1)!.count).toBe(12)
    // It follows the run as it grows.
    push([{ op: 'completed', id: 'toolu_task-r12', status: 'done' },
      { op: 'started', id: 'toolu_task-r13', kind: 'tool', parent: 'toolu_task', name: 'Read', tool_kind: 'read', title: '/repo/file13.ts' }])
    expect(within(screen.getByRole('dialog')).getByText('Explore - 13 steps')).toBeInTheDocument()
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('Collapse all closes every fold, and a fold stays open across its row remounting', () => {
    const { socket, push } = fakeSocket()
    const { container } = render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    push([bash('toolu_a', 'ls'), bash('toolu_b', 'pwd')])
    const collapse = screen.getByRole('button', { name: 'Collapse all' })
    expect(collapse).toBeDisabled()
    const folds = () => [...container.querySelectorAll<HTMLDetailsElement>('[data-index] details')]
    const [first, second] = folds()
    setOpen(first, true)
    setOpen(second, true)
    expect(container.querySelectorAll('[data-slot="tool-card"]')).toHaveLength(2)

    // The first row leaves the virtualizer's window and comes back: still open.
    windowed.from = 1
    push([user('u1', 'next')])
    expect(container.querySelector('[data-index="0"]')).toBeNull()
    windowed.from = null
    push([user('u2', 'again')])
    const back = container.querySelector('[data-index="0"] details') as HTMLDetailsElement
    expect(back.open).toBe(true)
    expect(container.querySelectorAll('[data-slot="tool-card"]')).toHaveLength(2)

    expect(collapse).toBeEnabled()
    fireEvent.click(collapse)
    expect(container.querySelectorAll('[data-slot="tool-card"]')).toHaveLength(0)
    expect(folds().every((d) => !d.open)).toBe(true)
    expect(collapse).toBeDisabled()
  })

  it('a fold opened in a chat that fits the screen keeps following the end', () => {
    const { socket, push } = fakeSocket()
    const { container } = render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    const box = screen.getByRole('region', { name: 'Conversation' })
    const at = { height: 200, top: 0 }
    geometry(box, at)
    push([user('u1', 'one'), bash('toolu_a', 'ls')])
    setOpen(container.querySelector('[data-index="1"] details') as HTMLDetailsElement, true)
    expect(screen.queryByRole('button', { name: 'Jump to latest' })).toBeNull()
    at.height = 1600
    push([user('u2', 'two')])
    expect(at.top).toBe(1600)
  })

  it('opening a fold lets go of the end, so the row does not jump', () => {
    const { socket, push } = fakeSocket()
    const { container } = render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    const box = screen.getByRole('region', { name: 'Conversation' })
    const at = { height: 1000, top: 0 }
    geometry(box, at)
    push([user('u1', 'one'), bash('toolu_a', 'ls')])
    expect(at.top).toBe(1000)

    // The reader opens the last row at the end: the card grows under it.
    at.height = 1600
    setOpen(container.querySelector('[data-index="1"] details') as HTMLDetailsElement, true)
    expect(at.top).toBe(1000)
    expect(screen.getByRole('button', { name: 'Jump to latest' })).toBeInTheDocument()
    at.height = 2000
    push([user('u2', 'two')])
    expect(at.top).toBe(1000)
  })
})
