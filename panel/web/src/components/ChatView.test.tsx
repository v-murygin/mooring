import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'

import type { ChatFrame, SessionSocket } from '@/lib/sessionSocket'

// jsdom has no layout, so the real virtualizer would draw nothing. This one
// hands back every item and records what it was asked for.
const { virtualizerCalls, builds, paints, windowed } = vi.hoisted(() => ({
  virtualizerCalls: [] as Array<{ count: number; measureElement?: unknown }>,
  builds: { count: 0 },
  // The rows drawn, as the indexes the virtualizer would keep mounted; null draws all.
  windowed: { from: null as number | null },
  // Animation frames, run only when a test says the browser painted.
  paints: [] as Array<() => void>,
}))
vi.mock('@/chat/model', async (importOriginal) => {
  const real = await importOriginal<typeof import('@/chat/model')>()
  return {
    ...real,
    buildConversation: (...args: Parameters<typeof real.buildConversation>) => {
      builds.count += 1
      return real.buildConversation(...args)
    },
  }
})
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
      // Every row ever drawn is 40 high, as the real cache keeps a size per key.
      itemSizeCache: { get: () => 40 },
    }
  },
}))

import { ChatView } from './ChatView'

const MAIN = { main: 's1' }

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
  // Each file's lines laid end to end, as the agent sends them.
  const offsets = new Map<string, number>()
  const push = (lines: unknown[], file: unknown = MAIN) => {
    const f = file as { main?: string; subagent?: string }
    const key = f.main !== undefined ? `main:${f.main}` : `subagent:${f.subagent}`
    let offset = offsets.get(key) ?? 0
    const entries = lines.map((l) => {
      const line = JSON.stringify(l)
      const entry = { start: offset, end: offset + line.length + 1, line }
      offset = entry.end
      return entry
    })
    offsets.set(key, offset)
    deliver({ t: 'chat', file, entries })
  }
  function receive(frame: ChatFrame) {
    act(() => { for (const cb of [...chat]) cb(frame) })
  }
  function deliver(frame: ChatFrame) {
    receive(frame)
    paint()
  }
  const refuse = () => { act(() => { for (const cb of [...errors]) cb() }) }
  return { socket, push, deliver, receive, refuse, state, resumes }
}

function paint() {
  act(() => { for (const cb of paints.splice(0)) cb() })
}

const user = (uuid: string, content: string) => ({ type: 'user', uuid, message: { role: 'user', content } })
const toolUse = (uuid: string, id: string, name: string, input: unknown) => ({
  type: 'assistant', uuid, message: { id: `m-${uuid}`, role: 'assistant', content: [{ type: 'tool_use', id, name, input }] },
})
const toolResult = (uuid: string, id: string, isError = false) => ({
  type: 'user', uuid, message: { role: 'user', content: [{ type: 'tool_result', tool_use_id: id, content: 'ok', is_error: isError }] },
})
const TASK_FILE = { subagent: 'a1', tool_use_id: 'toolu_task', agent_type: 'Explore' }
/** A Task call and its subagent's `steps` Read calls, the last one still running. */
function taskRun(push: (lines: unknown[], file?: unknown) => void, steps: number) {
  push([
    user('u0', 'look around'),
    toolUse('t0', 'toolu_task', 'Task', { description: 'Explore the repo', prompt: 'Read the files', subagent_type: 'Explore' }),
  ])
  const lines: unknown[] = [user('s-u', 'Read the files')]
  for (let n = 1; n <= steps; n++) {
    lines.push(toolUse(`s${n}`, `toolu_r${n}`, 'Read', { file_path: `/repo/file${n}.ts` }))
    if (n < steps) lines.push(toolResult(`s${n}r`, `toolu_r${n}`, n === 2))
  }
  push(lines, TASK_FILE)
}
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
const reply = (uuid: string, text: string) => ({
  type: 'assistant', uuid, message: { id: `m-${uuid}`, role: 'assistant', content: [{ type: 'text', text }] },
})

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
    expect(screen.getByText('Mac offline - the conversation shows when it is back')).toBeInTheDocument()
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
    // jsdom has no layout: the box's geometry is the test's.
    let height = 1000
    let top = 0
    Object.defineProperty(box, 'scrollHeight', { get: () => height })
    Object.defineProperty(box, 'clientHeight', { get: () => 300 })
    Object.defineProperty(box, 'scrollTop', { get: () => top, set: (v: number) => { top = v } })

    push([user('u1', 'one')])
    expect(top).toBe(1000)
    height = 1400
    push([user('u2', 'two')])
    expect(top).toBe(1400)

    // The reader scrolls up: new lines no longer move the box.
    top = 200
    fireEvent.scroll(box)
    height = 1800
    push([user('u3', 'three')])
    expect(top).toBe(200)

    // Back at the end, it follows again.
    top = 1800 - 300
    fireEvent.scroll(box)
    height = 2200
    push([user('u4', 'four')])
    expect(top).toBe(2200)
  })

  it('jump to latest shows after scrolling up and re-pins on press', () => {
    const { socket, push } = fakeSocket()
    render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    const box = screen.getByRole('region', { name: 'Conversation' })
    let height = 1000
    let top = 0
    Object.defineProperty(box, 'scrollHeight', { get: () => height })
    Object.defineProperty(box, 'clientHeight', { get: () => 300 })
    Object.defineProperty(box, 'scrollTop', { get: () => top, set: (v: number) => { top = v } })
    const jump = () => screen.queryByRole('button', { name: 'Jump to latest' })

    push([user('u1', 'one')])
    expect(top).toBe(1000)
    expect(jump()).toBeNull()

    // The reader scrolls up: the button shows, and new lines leave the box be.
    top = 200
    fireEvent.scroll(box)
    expect(jump()).not.toBeNull()
    height = 1400
    push([user('u2', 'two')])
    expect(top).toBe(200)

    // Pressed: at the end, the button gone, and following again.
    fireEvent.click(jump()!)
    expect(top).toBe(1400)
    expect(jump()).toBeNull()
    expect(document.activeElement).toBe(box)
    height = 1800
    push([user('u3', 'three')])
    expect(top).toBe(1800)
  })

  it('renders frames as conversation items', () => {
    const { socket, push, state, resumes } = fakeSocket()
    render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    // It asks for the stream on mount, from an empty since.
    expect(resumes).toEqual([{}])
    expect(screen.getByText('Loading conversation…')).toBeInTheDocument()
    push([user('u1', 'hello there'), reply('a1', 'general kenobi')])
    expect(screen.getByText('hello there')).toBeInTheDocument()
    expect(screen.getByText('general kenobi')).toBeInTheDocument()
    expect(screen.queryByText('No conversation yet')).toBeNull()
    // The socket reads the view's own since.
    expect(Object.keys(state.since())).toEqual(['main:s1'])
  })

  it('a gap re-attaches from the view', () => {
    const { socket, push, deliver, resumes } = fakeSocket()
    render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    push([user('u1', 'one')])
    const end = JSON.stringify(user('u1', 'one')).length + 1
    expect(resumes).toEqual([{}])
    // A frame that starts past the end of what was taken.
    deliver({ t: 'chat', file: MAIN, entries: [{ start: end + 50, end: end + 90, line: JSON.stringify(user('u9', 'later')) }] })
    expect(resumes).toEqual([{}, { 'main:s1': end }])
    expect(screen.queryByText('later')).toBeNull()
  })

  it('the debug toggle shows hidden entries', () => {
    const { socket, push } = fakeSocket()
    const { unmount } = render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    push([
      { type: 'api-request', id: 'r1', sessionId: 's1' },
      user('u1', 'visible'),
      { type: 'attachment', uuid: 'att1', attachment: { type: 'skill_listing' } },
    ])
    expect(screen.getByText('visible')).toBeInTheDocument()
    expect(screen.queryByText('api-request')).toBeNull()
    expect(screen.queryByText('skill_listing')).toBeNull()
    const toggle = screen.getByRole('button', { name: 'Debug' })
    expect(toggle).toHaveAttribute('aria-pressed', 'false')
    fireEvent.click(toggle)
    expect(toggle).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText('api-request')).toBeInTheDocument()
    expect(screen.getByText('skill_listing')).toBeInTheDocument()
    unmount()

    // Remembered for the next view.
    const again = fakeSocket()
    render(<ChatView socket={again.socket} origin="platform" onTitle={() => {}} />)
    expect(screen.getByRole('button', { name: 'Debug' })).toHaveAttribute('aria-pressed', 'true')
  })

  it('a slash command is one divider, not its raw tags', () => {
    const { socket, push } = fakeSocket()
    const { container } = render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    push([
      user('u1', '<command-name>/compact</command-name>\n  <command-message>compact</command-message>\n  <command-args></command-args>'),
      user('u2', '<local-command-stdout>\u001b[2mCompacted\u001b[22m</local-command-stdout>'),
      user('u3', '<command-name>/clear</command-name>\n  <command-message>clear</command-message>\n  <command-args></command-args>'),
      { type: 'system', subtype: 'local_command', uuid: 'd3', content: '<local-command-stdout></local-command-stdout>',
        level: 'info', commandRun: { command: 'clear', args: '' } },
    ])
    expect(container.textContent).not.toMatch(/command-name|local-command/)
    expect(container.textContent).not.toContain('\u001b')
    expect(screen.getByText('/compact')).toBeInTheDocument()
    expect(screen.getByText('Compacted')).toBeInTheDocument()
    expect(screen.getAllByText('/clear')).toHaveLength(1)
  })

  it('a prompt that only quotes a command tag stays a prompt', () => {
    const { socket, push } = fakeSocket()
    render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    push([
      user('u1', 'why does the log show <command-name>/x</command-name> here?'),
      user('u2', '<command-message>review is running</command-message>\n<command-name>/review</command-name>\n<command-args>42</command-args>'),
    ])
    expect(screen.getByText('why does the log show <command-name>/x</command-name> here?')).toBeInTheDocument()
    expect(screen.queryByText('/x')).toBeNull()
    expect(screen.getByText('/review 42')).toBeInTheDocument()
  })

  it('the slash-command check is linear: 200 repeated tags and text render at once', () => {
    const { socket, push } = fakeSocket()
    render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    const text = '<li>a</li>'.repeat(200) + ' and then some text'
    const started = performance.now()
    push([
      user('u1', text),
      user('u2', '<command-name>/compact</command-name>\n  <command-message>compact</command-message>\n  <command-args></command-args>'),
      user('u3', 'see <command-name>/y</command-name> in the log'),
    ])
    expect(performance.now() - started).toBeLessThan(100)
    expect(screen.getByText('/compact')).toBeInTheDocument()
    expect(screen.getByText('see <command-name>/y</command-name> in the log')).toBeInTheDocument()
    expect(screen.queryByText('/y')).toBeNull()
  })

  it('frames arriving together cause one rebuild, and the view is the same', () => {
    const lines = Array.from({ length: 50 }, (_, i) => user(`u${i}`, `message ${i}`))
    const batched = fakeSocket()
    const { container } = render(<ChatView socket={batched.socket} origin="platform" onTitle={() => {}} />)
    const before = builds.count
    let offset = 0
    for (const line of lines) {
      const text = JSON.stringify(line)
      batched.receive({ t: 'chat', file: MAIN, entries: [{ start: offset, end: offset + text.length + 1, line: text }] })
      offset += text.length + 1
    }
    expect(builds.count).toBe(before)                   // nothing drawn before the paint
    paint()
    expect(builds.count).toBe(before + 1)
    const drawn = container.textContent
    cleanup()

    const single = fakeSocket()
    const again = render(<ChatView socket={single.socket} origin="platform" onTitle={() => {}} />)
    single.push(lines)
    expect(again.container.textContent).toBe(drawn)
    expect(drawn).toContain('message 49')
  })

  it('draws the conversation in a hidden tab, where no frame is painted', () => {
    // A draw that waits for a paint would leave a hidden tab on "Loading conversation".
    // Only the timeouts are faked: the
    // animation frames stay the stub's, which runs none until `paint()`.
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    try {
      const fake = fakeSocket()
      render(<ChatView socket={fake.socket} origin="platform" onTitle={() => {}} />)
      fake.receive({ t: 'chat', file: MAIN, entries: [{ start: 0, end: 40, line: JSON.stringify(user('u1', 'hidden hello')) }] })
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

  it('ai-title reaches onTitle', () => {
    const onTitle = vi.fn()
    const { socket, push } = fakeSocket()
    render(<ChatView socket={socket} origin="platform" onTitle={onTitle} />)
    push([user('u1', 'hi'), { type: 'ai-title', aiTitle: 'Fix the build', sessionId: 's1' }])
    expect(onTitle).toHaveBeenLastCalledWith('Fix the build')
    push([reply('a1', 'on it')])
    expect(onTitle).toHaveBeenCalledTimes(1)
    push([{ type: 'ai-title', aiTitle: 'Fix the flaky build', sessionId: 's1' }])
    expect(onTitle).toHaveBeenLastCalledWith('Fix the flaky build')
    expect(onTitle).toHaveBeenCalledTimes(2)
  })

  it('external sessions show the read-only note', () => {
    const { socket } = fakeSocket()
    const { container, unmount } = render(<ChatView socket={socket} origin="external" onTitle={() => {}} />)
    const note = [...container.querySelectorAll('p')].find((p) => p.textContent?.startsWith('Started outside'))
    expect(note?.textContent).toBe(
      'Started outside the platform - read-only. Use tether run or Resume in platform to type here.')
    expect(note?.querySelector('code')?.textContent).toBe('tether run')
    unmount()

    const platform = fakeSocket()
    render(<ChatView socket={platform.socket} origin="platform" onTitle={() => {}} />)
    expect(screen.queryByText(/Started outside the platform/)).toBeNull()
  })

  it('shows Loading until the first frame, and the empty replay-done frame means empty', () => {
    const { socket, deliver } = fakeSocket()
    render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    expect(screen.getByRole('status')).toHaveTextContent('Loading conversation…')
    expect(screen.queryByText('No conversation yet')).toBeNull()
    deliver({ t: 'chat', file: MAIN, entries: [] })
    expect(screen.getByText('No conversation yet')).toBeInTheDocument()
    expect(screen.queryByText('Loading conversation…')).toBeNull()
  })

  it('an agent that sends no replay-done frame is empty 5 s after the socket opens, and a new socket loads again', () => {
    vi.useFakeTimers({ toFake: ['setTimeout', 'clearTimeout'] })
    try {
      const first = fakeSocket()
      const view = render(<ChatView socket={first.socket} origin="platform" onTitle={() => {}} />)
      act(() => { vi.advanceTimersByTime(4900) })
      expect(screen.getByText('Loading conversation…')).toBeInTheDocument()
      act(() => { vi.advanceTimersByTime(100) })
      expect(screen.getByText('No conversation yet')).toBeInTheDocument()

      const second = fakeSocket()
      view.rerender(<ChatView socket={second.socket} origin="platform" onTitle={() => {}} />)
      expect(screen.getByText('Loading conversation…')).toBeInTheDocument()
      act(() => { vi.advanceTimersByTime(5000) })
      expect(screen.getByText('No conversation yet')).toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })

  it('subagent runs whose call is not loaded are one row at the top, opened as a compact list', () => {
    const { socket, push } = fakeSocket()
    const { container } = render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    push([user('u1', 'hello'), reply('a1', 'hi')])
    for (let n = 0; n < 30; n++) {
      push([user(`o${n}`, `old work ${n}`)], { subagent: `old${n}`, tool_use_id: `toolu_gone${n}`, agent_type: 'Explore' })
    }
    const rows = container.querySelectorAll('[data-index]')
    expect(rows).toHaveLength(3)
    const earlier = rows[0].querySelector('details')!
    expect(within(earlier.querySelector('summary')!).getByText('30 subagent runs not linked to a call')).toBeInTheDocument()
    expect(screen.queryByText('old work 0')).toBeNull()

    setOpen(earlier, true)
    const lines = within(earlier).getAllByRole('button', { name: /^Subagent Explore/ })
    expect(lines).toHaveLength(30)
    // A line opens its run in the sheet.
    fireEvent.click(lines[3])
    const sheet = screen.getByRole('dialog')
    expect(within(sheet).getByText('old work 3')).toBeInTheDocument()
  })

  it('the full run opens in the run sheet, with its own list', () => {
    const { socket, push } = fakeSocket()
    const { container } = render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    taskRun(push, 12)
    const summary = container.querySelector<HTMLElement>('[data-slot="run-summary"]')!
    expect(within(summary).getAllByRole('listitem')).toHaveLength(3)
    expect(screen.queryByText('/repo/file1.ts')).toBeNull()
    fireEvent.click(within(summary).getByRole('button', { name: 'Show full run' }))
    const sheet = screen.getByRole('dialog')
    expect(within(sheet).getByRole('heading')).toHaveTextContent('Task Explore the repo')
    expect(within(sheet).getByText('Explore - 12 steps')).toBeInTheDocument()
    const list = within(sheet).getByRole('region', { name: 'Subagent run' })
    expect(within(list).getByText('/repo/file1.ts')).toBeInTheDocument()
    expect(within(list).getByText('/repo/file12.ts')).toBeInTheDocument()
    // The sheet's list is its own virtualized one.
    expect(virtualizerCalls.at(-1)!.count).toBe(13)
    fireEvent.click(within(sheet).getByRole('button', { name: 'Close' }))
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('Collapse all closes every fold, and a fold stays open across its row remounting', () => {
    const { socket, push } = fakeSocket()
    const { container } = render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    push([
      toolUse('t1', 'toolu_a', 'Bash', { command: 'ls' }),
      toolUse('t2', 'toolu_b', 'Bash', { command: 'pwd' }),
    ])
    const collapse = screen.getByRole('button', { name: 'Collapse all' })
    expect(collapse).toBeDisabled()
    const folds = () => [...container.querySelectorAll<HTMLDetailsElement>('[data-index] > div > div > div details')]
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

  it('the unlinked runs row appearing above, or leaving, a reader scrolled up keeps their place', () => {
    const { socket, push } = fakeSocket()
    const { container } = render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    const box = screen.getByRole('region', { name: 'Conversation' })
    const at = { height: 1000, top: 0 }
    geometry(box, at)
    push([user('u1', 'one'), reply('a1', 'hi'), user('u2', 'two')])
    at.top = 200
    fireEvent.scroll(box)
    push([user('o1', 'old work')], { subagent: 'old1', tool_use_id: 'toolu_gone', agent_type: 'Explore' })
    expect(at.top).toBe(240)                                // the new row's height
    push([user('o2', 'more old work')], { subagent: 'old2', tool_use_id: 'toolu_gone2', agent_type: null })
    expect(at.top).toBe(240)                                // the row was there already
    push([user('u3', 'three')])
    expect(at.top).toBe(240)

    // The runs' calls arrive: once the last is loaded the row leaves the top, and the
    // box moves back up by its height.
    push([toolUse('t1', 'toolu_gone', 'Task', { description: 'one' })])
    expect(container.querySelector('[data-index="0"]')!.textContent).toContain('1 subagent run not linked')
    expect(at.top).toBe(240)
    push([toolUse('t2', 'toolu_gone2', 'Task', { description: 'two' })])
    expect(container.querySelector('[data-index="0"]')!.textContent).not.toContain('not linked')
    expect(at.top).toBe(200)
  })

  it('a fold opened in a chat that fits the screen keeps following the end', () => {
    const { socket, push } = fakeSocket()
    const { container } = render(<ChatView socket={socket} origin="platform" onTitle={() => {}} />)
    const box = screen.getByRole('region', { name: 'Conversation' })
    const at = { height: 200, top: 0 }
    geometry(box, at)
    push([user('u1', 'one'), toolUse('t1', 'toolu_a', 'Bash', { command: 'ls' })])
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
    push([user('u1', 'one'), toolUse('t1', 'toolu_a', 'Bash', { command: 'ls' })])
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
