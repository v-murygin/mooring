import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

import type { SessionDetail } from '@/api/sessions'
import { ControlStrip } from '@/components/ControlStrip'
import { openSessionSocket } from '@/lib/sessionSocket'

class FakeWebSocket {
  static instances: FakeWebSocket[] = []
  static readonly OPEN = 1
  static readonly CLOSED = 3
  readyState = 0
  sent: unknown[] = []
  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onerror: (() => void) | null = null
  onmessage: ((ev: { data: string }) => void) | null = null
  constructor(readonly url: string) { FakeWebSocket.instances.push(this) }
  send(data: string) { this.sent.push(JSON.parse(data)) }
  close() { this.readyState = 3; this.onclose?.() }
  open() { this.readyState = 1; this.onopen?.() }
  push(frame: unknown) { act(() => this.onmessage?.({ data: JSON.stringify(frame) })) }
}

// The `/` answer is cached per session for a minute: each test its own id.
let nextId = 100

function detail(id: number): SessionDetail {
  return {
    session: {
      id, machine_id: 2, machine_name: 'studio', online: true, account: 1, origin: 'platform',
      title: 'Fix it', cwd: '/Users/me/app', model: 'opus', effort: 'high', permission_mode: 'auto',
      state: 'idle', display_state: 'idle', needs_input_kind: null, markers: [], agent: 'claude',
      generation: 3, meta: {}, created_at: '2026-11-20T10:00:00Z', last_activity_at: null,
      ended_at: null, end_reason: null, tmux_name: `cs-${id}`, report: null, report_status: null,
      report_attachments: null,
    },
    events: [],
    answer: { buttons: [], reason: null },
  }
}

type Reply = { status: number; body: unknown }
let commandsReply: Reply
let filesReply: (q: string) => Reply
let fetchMock: ReturnType<typeof vi.fn>

// The live session's commands as Claude reported them: nothing else is offered.
const COMMANDS = [
  { name: 'clear', description: 'Clear the conversation history', argument_hint: null },
  { name: 'code-review', description: 'Review the current diff or a PR for bugs', argument_hint: '[pr]' },
  { name: 'code-review:code-review', description: '', argument_hint: null },
  { name: 'deploy', description: 'Build and deploy', argument_hint: null },
  { name: 'help', description: 'Show help', argument_hint: null },
  { name: 'model', description: 'Set the model', argument_hint: '[model]' },
  { name: 'review', description: 'Same as /code-review', argument_hint: null },
]

beforeEach(() => {
  // jsdom lays nothing out and has no scrollIntoView.
  Element.prototype.scrollIntoView = vi.fn()
  vi.stubGlobal('WebSocket', FakeWebSocket)
  commandsReply = { status: 200, body: { items: COMMANDS } }
  filesReply = () => ({ status: 200, body: { items: [], truncated: false } })
  fetchMock = vi.fn(async (url: string, _init?: RequestInit) => {
    const u = new URL(url, 'http://x')
    const r = u.pathname.endsWith('/commands') ? commandsReply : filesReply(u.searchParams.get('q') ?? '')
    return new Response(JSON.stringify(r.body), { status: r.status })
  })
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  FakeWebSocket.instances = []
})

function setup({ features = true } = {}) {
  const id = nextId++
  const socket = openSessionSocket(String(id), { chat: false })
  const ws = FakeWebSocket.instances[0]
  ws.open()
  render(<ControlStrip socket={socket} detail={detail(id)} onAnswered={() => {}} features={features} />)
  const box = screen.getByLabelText('Message') as HTMLTextAreaElement
  act(() => box.focus())
  return { id, ws, box }
}

/** Types `value` as the whole box, the caret at its end (or at `caret`). */
function type(box: HTMLTextAreaElement, value: string, caret = value.length) {
  fireEvent.change(box, { target: { value } })
  act(() => {
    box.setSelectionRange(caret, caret)
    box.dispatchEvent(new Event('select'))
  })
}

const key = (box: HTMLTextAreaElement, k: string, init: KeyboardEventInit = {}) =>
  fireEvent.keyDown(box, { key: k, ...init })

const promptsSent = (ws: FakeWebSocket) => ws.sent.filter((f) => (f as { t: string }).t === 'prompt')
const filesCalls = () => fetchMock.mock.calls.map(([u]) => u as string).filter((u) => u.includes('/files'))

describe('ComposerAutocomplete', () => {
  it('/ at start opens the list, not mid-text', async () => {
    const { box } = setup()
    expect(box).toHaveAttribute('role', 'combobox')
    expect(box).toHaveAttribute('aria-autocomplete', 'list')
    expect(box).toHaveAttribute('aria-expanded', 'false')

    type(box, 'look /rev')
    expect(screen.queryByRole('listbox')).toBeNull()

    type(box, '/')
    const list = await screen.findByRole('listbox', { name: 'Commands' })
    expect(box).toHaveAttribute('aria-expanded', 'true')
    expect(box).toHaveAttribute('aria-controls', list.id)
    // Only the session's own commands, once the Mac answers: no list of the panel's own.
    expect(await within(list).findByText('/deploy')).toBeInTheDocument()
    expect(within(list).getAllByRole('option').map((o) => o.firstChild?.textContent)).toEqual([
      '/clear', '/code-review', '/code-review:code-review', '/deploy', '/help', '/review',
    ])
    expect(within(list).queryByText('/mcp')).toBeNull()
    expect(within(list).queryByText(/opens a menu/)).toBeNull()
    // The argument hint leads the description.
    expect(within(list).getByText('/code-review').nextSibling).toHaveTextContent('[pr] - Review the current diff or a PR for bugs')
    // Never offered, even when Claude lists them: typed, they save the owner's default model.
    expect(within(list).queryByText('/model')).toBeNull()
    expect(within(list).queryByText('/effort')).toBeNull()

    type(box, '/dep')
    expect(within(screen.getByRole('listbox')).getAllByRole('option').map((o) => o.firstChild?.textContent))
      .toEqual(['/deploy'])
    // Prefix first, then letters in order.
    type(box, '/rev')
    const names = within(screen.getByRole('listbox')).getAllByRole('option').map((o) => o.firstChild?.textContent)
    expect(names.slice(0, 1)).toEqual(['/review'])
    expect(names).toContain('/code-review:code-review')
    expect(names.indexOf('/review')).toBeLessThan(names.indexOf('/code-review:code-review'))
  })

  it('offers /code-review with its words, and /review as its alias', async () => {
    const { box } = setup()
    type(box, '/code-r')
    const option = (name: string) => within(screen.getByRole('listbox')).getAllByRole('option')
      .find((o) => o.firstChild?.textContent === name)
    await screen.findByRole('listbox')
    expect(option('/code-review')).toHaveTextContent('Review the current diff or a PR for bugs')
    type(box, '/review')
    expect(option('/review')).toHaveTextContent('Same as /code-review')
  })

  it('Enter accepts /review and the key never reaches the composer', async () => {
    const { ws, box } = setup()
    type(box, '/revi')
    await screen.findByRole('listbox')
    key(box, 'Enter')
    expect(box).toHaveValue('/review ')
    expect(box.selectionStart).toBe(8)
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(promptsSent(ws)).toEqual([])
    // Tab accepts too, Cmd+Enter is the composer's and sends.
    type(box, '/cle')
    key(box, 'Tab')
    expect(box).toHaveValue('/clear ')
    key(box, 'Enter', { metaKey: true })
    expect(promptsSent(ws)).toEqual([expect.objectContaining({ text: '/clear ' })])
  })

  it('@src/A queries files?q=src/A once after the debounce', async () => {
    const { box } = setup()
    filesReply = (q) => ({ status: 200, body: { items: q ? [{ path: 'src/App.tsx', dir: false }] : [], truncated: false } })
    type(box, 'look at @')
    type(box, 'look at @s')
    type(box, 'look at @src/')
    type(box, 'look at @src/A')
    const list = await screen.findByRole('listbox', { name: 'Files' })
    expect(await within(list).findByText('App.tsx')).toBeInTheDocument()
    expect(filesCalls()).toEqual(['/_api/sessions/' + (nextId - 1) + '/files?q=src%2FA'])
    expect(within(list).getByText('src/')).toBeInTheDocument()
    fireEvent.click(within(list).getByText('App.tsx'))
    expect(box).toHaveValue('look at @src/App.tsx ')
    expect(screen.queryByRole('listbox')).toBeNull()
  })

  it('an empty @ lists the top level; a folder keeps the list open on its children', async () => {
    const { box } = setup()
    filesReply = (q) => ({
      status: 200,
      body: {
        items: q === 'src/' ? [{ path: 'src/lib', dir: true }, { path: 'src/main.ts', dir: false }]
          : q === '' ? [{ path: 'src', dir: true }, { path: 'README.md', dir: false }] : [],
        truncated: false,
      },
    })
    type(box, '@')
    const list = await screen.findByRole('listbox', { name: 'Files' })
    expect(await within(list).findByText('src/')).toBeInTheDocument()
    expect(within(list).getAllByText('top level')).toHaveLength(2)
    key(box, 'Enter')
    expect(box).toHaveValue('@src/')
    expect(screen.getByRole('listbox')).toBeInTheDocument()
    expect(await screen.findByText('main.ts')).toBeInTheDocument()
    expect(filesCalls().at(-1)).toMatch(/files\?q=src%2F$/)
  })

  it('Esc closes the list until the token changes', async () => {
    const { box } = setup()
    type(box, '/')
    await screen.findByRole('listbox')
    key(box, 'Escape')
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(box).toHaveAttribute('aria-expanded', 'false')
    expect(box).not.toHaveAttribute('aria-controls')
    expect(box).not.toHaveAttribute('aria-activedescendant')
    type(box, '/c')
    expect(screen.queryByRole('listbox')).toBeNull()
    type(box, '')
    type(box, '/')
    expect(await screen.findByRole('listbox')).toBeInTheDocument()
  })

  it('options have role=option and the active descendant moves', async () => {
    const { box } = setup()
    type(box, '/')
    const list = await screen.findByRole('listbox')
    await within(list).findByText('/deploy')
    const options = within(list).getAllByRole('option')
    expect(options[0]).toHaveAttribute('aria-selected', 'true')
    expect(box).toHaveAttribute('aria-activedescendant', options[0].id)
    key(box, 'ArrowDown')
    expect(box).toHaveAttribute('aria-activedescendant', options[1].id)
    expect(options[1]).toHaveAttribute('aria-selected', 'true')
    expect(options[0]).toHaveAttribute('aria-selected', 'false')
    key(box, 'ArrowUp')
    key(box, 'ArrowUp')
    // Up from the first wraps to the last.
    expect(box).toHaveAttribute('aria-activedescendant', options.at(-1)!.id)
    // The box never took the arrows as a caret move or a newline.
    expect(box).toHaveValue('/')
  })

  it('offline state: a Mac that cannot be reached says so, and nothing is listed', async () => {
    const { box } = setup()
    commandsReply = { status: 503, body: { detail: 'machine offline' } }
    filesReply = () => ({ status: 503, body: { detail: 'machine offline' } })
    type(box, '/')
    expect(await screen.findByText('Mac offline')).toBeInTheDocument()
    expect(within(screen.getByRole('listbox')).queryAllByRole('option')).toEqual([])
    type(box, '@')
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Mac offline'))
    filesReply = () => ({ status: 504, body: { detail: 'machine did not answer' } })
    type(box, '@x')
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('No answer from the Mac'))
  })

  it('shows Loading... and No matches', async () => {
    const { box } = setup()
    let release: (r: Response) => void = () => {}
    fetchMock.mockImplementationOnce(() => new Promise<Response>((resolve) => { release = resolve }))
    type(box, '@zz')
    expect(await screen.findByText('Loading...')).toBeInTheDocument()
    await waitFor(() => expect(filesCalls()).toHaveLength(1))
    expect(screen.getByText('Loading...')).toBeInTheDocument()
    await act(async () => release(new Response(JSON.stringify({ items: [] }), { status: 200 })))
    expect(await screen.findByText('No matches')).toBeInTheDocument()
  })

  it('below agent 0.4.0 neither / nor @ shows a list, and nothing is asked', async () => {
    const { box } = setup({ features: false })
    type(box, '/')
    await new Promise((r) => setTimeout(r, 50))
    expect(screen.queryByRole('listbox')).toBeNull()
    type(box, '@src')
    await new Promise((r) => setTimeout(r, 200))
    expect(screen.queryByRole('listbox')).toBeNull()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('the / answer is asked for once a minute per session', async () => {
    const { box } = setup()
    type(box, '/')
    await screen.findByText('/deploy')
    type(box, '')
    type(box, '/d')
    await screen.findByText('/deploy')
    expect(fetchMock.mock.calls.filter(([u]) => String(u).endsWith('/commands'))).toHaveLength(1)
  })

  it('Enter, Tab, Up, Down and Esc are prevented while the list is open; Cmd+Enter is not', async () => {
    const { ws, box } = setup()
    type(box, '/re')
    await screen.findByRole('listbox')
    expect(key(box, 'ArrowDown')).toBe(false)
    expect(key(box, 'ArrowUp')).toBe(false)
    expect(key(box, 'Tab')).toBe(false)
    type(box, '/re')
    expect(key(box, 'Enter')).toBe(false)
    type(box, '/re')
    expect(key(box, 'Escape')).toBe(false)
    // Closed, the keys are the box's own again.
    expect(key(box, 'Enter')).toBe(true)
    expect(promptsSent(ws)).toEqual([])
  })

  it('a key the list takes never reaches the page', async () => {
    const { box } = setup()
    const page = vi.fn()
    window.addEventListener('keydown', page)
    try {
      type(box, '/re')
      await screen.findByRole('listbox')
      key(box, 'ArrowDown')
      key(box, 'Escape')
      expect(page).not.toHaveBeenCalled()
      // Closed, Esc is the page's again (a palette, a sheet).
      key(box, 'Escape')
      expect(page).toHaveBeenCalledTimes(1)
    } finally {
      window.removeEventListener('keydown', page)
    }
  })

  it('Cmd+Enter with the list open completes a partial /word and sends nothing', async () => {
    const { ws, box } = setup()
    type(box, '/revi')
    await screen.findByRole('listbox')
    // The list leaves the key alone: the composer's send asks the list, which
    // puts its highlighted command in the box instead.
    key(box, 'Enter', { metaKey: true })
    expect(promptsSent(ws)).toEqual([])
    expect(box).toHaveValue('/review ')
    key(box, 'Enter', { metaKey: true })
    expect(promptsSent(ws)).toEqual([expect.objectContaining({ text: '/review ' })])
  })

  it('/hel + Send sends nothing: the tap completes it to /help', async () => {
    const { ws, box } = setup()
    type(box, '/hel')
    await screen.findByRole('listbox')
    // A tap on Send takes the focus first, which closes the list.
    act(() => box.blur())
    expect(screen.queryByRole('listbox')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(promptsSent(ws)).toEqual([])
    expect(box).toHaveValue('/help ')
    expect(document.activeElement).toBe(box)
  })

  it('a partial /word with no list to complete from is refused with a note', async () => {
    const { ws, box } = setup()
    // No match at all: nothing to complete to.
    type(box, '/zzzq')
    await screen.findByText('No matches')
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(promptsSent(ws)).toEqual([])
    expect(box).toHaveValue('/zzzq')
    expect(screen.getByText('Pick a command from the list - /zzzq is not one')).toBeInTheDocument()
    // The list closed with Esc: nothing is highlighted.
    type(box, '/hel')
    await screen.findByText('/help')
    key(box, 'Escape')
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(promptsSent(ws)).toEqual([])
    expect(box).toHaveValue('/hel')
    expect(screen.getByText('Pick a command from the list - /hel is not one')).toBeInTheDocument()
  })

  it('a lone /word is not "not one" while the command list is loading or failed', async () => {
    const note = 'The command list is still loading - try again in a moment'
    const { ws, box } = setup()
    // The answer is slow: a skill's exact name is no known command yet.
    let answer: (r: Response) => void = () => {}
    const real = fetchMock.getMockImplementation() as (url: string, init?: RequestInit) => Promise<Response>
    fetchMock.mockImplementation((url: string, init?: RequestInit) =>
      url.includes('/commands') ? new Promise<Response>((r) => { answer = r }) : real(url, init))
    type(box, '/deploy')
    key(box, 'Escape')
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(promptsSent(ws)).toEqual([])
    expect(screen.getByText(note)).toBeInTheDocument()
    expect(screen.queryByText(/is not one/)).toBeNull()
    // It arrives: the same send now goes through.
    await act(async () => { answer(new Response(JSON.stringify({ items: COMMANDS }), { status: 200 })) })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(promptsSent(ws)).toEqual([expect.objectContaining({ text: '/deploy' })])
  })

  it('a failed command list says the same, and a second send asks again', async () => {
    commandsReply = { status: 500, body: {} }
    const { ws, box } = setup()
    type(box, '/deploy')
    await screen.findByText('No answer from the Mac')
    commandsReply = { status: 200, body: { items: COMMANDS } }
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(promptsSent(ws)).toEqual([])
    expect(screen.getByText('The command list is still loading - try again in a moment')).toBeInTheDocument()
    await waitFor(() => expect(fetchMock.mock.calls.filter(([u]) => (u as string).includes('/commands'))).toHaveLength(2))
    await act(async () => { await new Promise((r) => setTimeout(r, 0)) })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(promptsSent(ws)).toEqual([expect.objectContaining({ text: '/deploy' })])
  })

  it('a lone path with a dot is sent as text', async () => {
    const { ws, box } = setup()
    type(box, '/notes.md')
    key(box, 'Escape')
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(promptsSent(ws)).toEqual([expect.objectContaining({ text: '/notes.md' })])
  })

  it('an exact name, a command with words after it and a path are sent as typed', async () => {
    const { ws, box } = setup()
    type(box, '/de')
    await screen.findByText('/deploy')
    const sent: string[] = []
    for (const typed of ['/deploy', '/help', '/review the diff', '/Users/me/shot.png']) {
      type(box, typed)
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
      const frame = promptsSent(ws).at(-1) as { text: string; ack: string } | undefined
      expect(frame?.text).toBe(typed)
      sent.push(frame!.text)
      ws.push({ t: 'ack', ack: frame!.ack, ok: false, reason: 'offline' })
      await waitFor(() => expect(box).toBeEnabled())
    }
    expect(sent).toHaveLength(4)
  })

  it('/model and /effort are never typed, with or without words', async () => {
    // Typed, they save the Mac's default model: the chip restarts instead.
    const { ws, box } = setup()
    for (const typed of ['/model haiku', '/model', '/effort high', ' /MODEL x']) {
      type(box, typed)
      key(box, 'Escape')
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
      expect(promptsSent(ws)).toEqual([])
      expect(box).toHaveValue(typed)
      expect(screen.getByText("Use the model chip - it changes this session's model, not the Mac's default")).toBeInTheDocument()
    }
  })

  it('below agent 0.4.0 a lone /word is sent as typed: there is no list to check it against', async () => {
    const { ws, box } = setup({ features: false })
    type(box, '/deploy')
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(promptsSent(ws)).toEqual([expect.objectContaining({ text: '/deploy' })])
  })

  it('Enter during IME composition changes nothing', async () => {
    const { ws, box } = setup()
    type(box, '/revi')
    await screen.findByRole('listbox')
    key(box, 'Enter', { isComposing: true })
    // Safari commits a composition with an Enter that says keyCode 229.
    key(box, 'Enter', { keyCode: 229 })
    key(box, 'Tab', { keyCode: 229 })
    expect(box).toHaveValue('/revi')
    expect(screen.getByRole('listbox')).toBeInTheDocument()
    expect(promptsSent(ws)).toEqual([])
  })

  it('a stale @ answer is never shown or accepted', async () => {
    const { box } = setup()
    const held: Array<(r: Response) => void> = []
    filesReply = (q) => ({ status: 200, body: { items: q === 'src/' ? [{ path: 'src/lib', dir: true }] : [] } })
    type(box, '@src/')
    expect(await screen.findByText('lib/')).toBeInTheDocument()
    fetchMock.mockImplementation(() => new Promise<Response>((resolve) => { held.push(resolve) }))
    type(box, '@src/ and @READ')
    expect(screen.queryByText('lib/')).toBeNull()
    expect(screen.queryAllByRole('option')).toEqual([])
    expect(key(box, 'Enter')).toBe(true)
    expect(box).toHaveValue('@src/ and @READ')
    expect(screen.getByRole('status')).toHaveTextContent('Loading...')
  })

  it('out-of-order @ answers show the newer one, and the old ask is aborted', async () => {
    const { box } = setup()
    const held = new Map<string, { resolve: (r: Response) => void; signal?: AbortSignal | null }>()
    fetchMock.mockImplementation((url: string, init?: RequestInit) => new Promise<Response>((resolve) => {
      held.set(new URL(url, 'http://x').searchParams.get('q') ?? '', { resolve, signal: init?.signal })
    }))
    const answer = (q: string, path: string) => act(async () => {
      held.get(q)!.resolve(new Response(JSON.stringify({ items: [{ path, dir: false }] }), { status: 200 }))
    })
    type(box, '@a')
    await waitFor(() => expect(held.has('a')).toBe(true))
    type(box, '@ab')
    await waitFor(() => expect(held.has('ab')).toBe(true))
    expect(held.get('a')!.signal?.aborted).toBe(true)
    await answer('ab', 'ab.ts')
    expect(await screen.findByText('ab.ts')).toBeInTheDocument()
    await answer('a', 'a.ts')
    expect(screen.queryByText('a.ts')).toBeNull()
    expect(screen.getByText('ab.ts')).toBeInTheDocument()
  })

  it('while open, aria-controls names a mounted listbox and the status line stays mounted', async () => {
    const { box } = setup()
    let release: (r: Response) => void = () => {}
    fetchMock.mockImplementationOnce(() => new Promise<Response>((resolve) => { release = resolve }))
    type(box, '@zz')
    const status = await screen.findByRole('status')
    expect(status).toHaveTextContent('Loading...')
    expect(document.getElementById(box.getAttribute('aria-controls')!)).toHaveAttribute('role', 'listbox')
    await waitFor(() => expect(filesCalls()).toHaveLength(1))
    await act(async () => release(new Response(JSON.stringify({ items: [{ path: 'zz.md', dir: false }] }), { status: 200 })))
    expect(await screen.findByText('zz.md')).toBeInTheDocument()
    // The same node, now with nothing to say.
    expect(screen.getByRole('status')).toBe(status)
    expect(status).toHaveTextContent('')
  })

  it('a path with whitespace is not offered', async () => {
    const { box } = setup()
    filesReply = () => ({
      status: 200,
      body: { items: [{ path: 'docs/My Notes.md', dir: false }, { path: 'docs/notes.md', dir: false }] },
    })
    type(box, '@docs/')
    expect(await screen.findByText('notes.md')).toBeInTheDocument()
    expect(screen.queryByText('My Notes.md')).toBeNull()
    expect(screen.getAllByRole('option')).toHaveLength(1)
  })
})
