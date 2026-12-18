import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import type { SessionDetail } from '@/api/sessions'

// Radix Select does not answer fireEvent in jsdom (DESIGN.md 11.2), so the
// account choice is a native select here, with the same props.
vi.mock('@/components/AccountSwitch', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/AccountSwitch')>()),
  AccountSelect: ({ value, onChange }: { value: number | null; onChange: (n: number | null) => void }) => (
    <select aria-label="Account" value={value ?? ''}
      onChange={(e) => onChange(e.target.value === '' ? null : Number(e.target.value))}>
      <option value="">The Mac's active account (#1)</option>
      <option value="1">Pin to #1</option>
      <option value="2">Pin to #2</option>
    </select>
  ),
}))

import { Session } from './Session'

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
  constructor(readonly url: string) {
    FakeWebSocket.instances.push(this)
    queueMicrotask(() => { this.readyState = 1; this.onopen?.() })
  }
  send(data: string) { this.sent.push(JSON.parse(data)) }
  close() { this.readyState = 3; this.onclose?.() }
}

function detail(over: Partial<SessionDetail['session']> = {}): SessionDetail {
  return {
    session: {
      id: 42, machine_id: 2, machine_name: 'studio', online: true, account: 1, origin: 'platform',
      title: 'Fix it', cwd: '/Users/me/app', model: 'opus', effort: 'high', permission_mode: 'auto',
      state: 'running', display_state: 'running', needs_input_kind: null, markers: [], agent: 'claude',
      generation: 3, meta: {}, created_at: '2026-11-20T10:00:00Z', last_activity_at: null,
      ended_at: null, end_reason: null, tmux_name: 'cs-42', report: null, report_status: null,
      report_attachments: null, ...over,
    },
    events: [],
    answer: { buttons: [], reason: null },
  }
}

const MACHINE = {
  id: 2, name: 'studio', online: true, last_seen_at: null, agent_version: null,
  cswap_version: null, roots: null, recent_folders: null, has_watchdog: false,
  non_ended_sessions: 1,
  accounts: [
    { agent: 'claude', id: 1, label: 'a@x', active: true, signed_in: true, usage: null },
    { agent: 'claude', id: 2, label: 'b@x', active: false, signed_in: true, usage: null },
  ],
  agents: [{
    agent: 'claude', version: '2.1.0', signed_in: true, default_model: 'opus',
    models: [
      { value: 'opus', label: 'Opus', efforts: ['low', 'medium', 'high', 'xhigh', 'max'] },
      { value: 'sonnet', label: 'Sonnet', efforts: ['low', 'medium', 'high', 'xhigh', 'max'] },
    ],
    modes: ['ask', 'auto_edit', 'plan', 'auto', 'allowed_only', 'full'],
    capabilities: { live_effort: false, plan_mode: true, fork_at: true, gates_commands: true, continue_on_mac: true },
  }],
}

let current: SessionDetail
const fetchMock = vi.fn()
const posts = (part: string) =>
  fetchMock.mock.calls.filter(([url, init]) => init?.method === 'POST' && String(url).includes(part))

beforeEach(() => {
  fetchMock.mockReset().mockImplementation(async (url: string) => {
    const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })
    if (url === '/_api/sessions/42') return json(current)
    if (url === '/_api/machines') return json({ machines: [MACHINE] })
    if (url.includes('/commands/')) {
      return json({ command: { id: 'c', type: 'stop', status: 'done', detail: null } })
    }
    return json({ command_id: 'c' }, 201)
  })
  vi.stubGlobal('fetch', fetchMock)
  vi.stubGlobal('WebSocket', FakeWebSocket)
})

/** `matches` for the phone-width query the Session screen asks. */
function stubWidth(phone: boolean) {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: phone && query === '(max-width: 767px)',
    media: query, onchange: null,
    addListener: () => {}, removeListener: () => {},
    addEventListener: () => {}, removeEventListener: () => {}, dispatchEvent: () => false,
  }))
}

// Node's own `localStorage` global shadows jsdom's and is unusable here.
function stubStorage() {
  const store = new Map<string, string>()
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => { store.set(k, v) },
    removeItem: (k: string) => { store.delete(k) },
  })
  return store
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  FakeWebSocket.instances = []
})

/** A fresh Session screen with some parts replaced, for the tests of the
 *  plug-in points; the rest of the file runs the real parts. */
async function sessionWith(mocks: Record<string, (orig: () => Promise<unknown>) => Promise<unknown>>) {
  vi.resetModules()
  for (const [path, factory] of Object.entries(mocks)) vi.doMock(path, factory)
  try {
    return (await import('./Session')).Session
  } finally {
    for (const path of Object.keys(mocks)) vi.doUnmock(path)
  }
}

const agentAt = (version: string | null) => {
  const base = fetchMock.getMockImplementation()!
  fetchMock.mockImplementation(async (url: string, init?: RequestInit) =>
    url === '/_api/machines'
      ? new Response(JSON.stringify({ machines: [{ ...MACHINE, agent_version: version }] }))
      : base(url, init))
}

function renderSession() {
  render(
    <MemoryRouter initialEntries={['/sessions/42']}>
      <Routes><Route path="/sessions/:id" element={<Session />} /></Routes>
    </MemoryRouter>,
  )
}

describe('Session', () => {
  it('refreshes the detail every 3 s while the page is visible', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      current = detail()
      renderSession()
      expect(await screen.findByRole('heading', { level: 1, name: 'Fix it' })).toBeInTheDocument()
      const gets = () => fetchMock.mock.calls.filter(([url]) => url === '/_api/sessions/42').length
      const before = gets()
      await act(async () => { await vi.advanceTimersByTimeAsync(3000) })
      expect(gets()).toBe(before + 1)
      await act(async () => { await vi.advanceTimersByTimeAsync(3000) })
      expect(gets()).toBe(before + 2)
    } finally {
      vi.useRealTimers()
    }
  })

  it('shows a loading skeleton until the detail lands', async () => {
    fetchMock.mockImplementation(() => new Promise(() => {}))
    renderSession()
    expect(screen.getByRole('status')).toHaveTextContent('Loading')
    expect(screen.queryByRole('heading', { level: 1 })).toBeNull()
  })

  it("says core's refusal when the session cannot be read", async () => {
    fetchMock.mockImplementation(async () => new Response(JSON.stringify({ detail: 'session not found' }), { status: 404 }))
    renderSession()
    expect(await screen.findByText('session not found')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { level: 1 })).toBeNull()
  })

  it('says No such session for a path that names none, and asks core nothing', async () => {
    // `/sessions/new` must not print "[object Object]".
    render(
      <MemoryRouter initialEntries={['/sessions/new']}>
        <Routes><Route path="/sessions/:id" element={<Session />} /></Routes>
      </MemoryRouter>,
    )
    expect(screen.getByText('No such session')).toBeInTheDocument()
    expect(screen.queryByText(/object/)).toBeNull()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('keeps the session on screen and shows the stale banner when a refresh fails', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      current = detail()
      renderSession()
      expect(await screen.findByRole('heading', { level: 1, name: 'Fix it' })).toBeInTheDocument()
      expect(screen.queryByText('Showing older data')).toBeNull()
      fetchMock.mockImplementation(async () => new Response('{}', { status: 502 }))
      await act(async () => { await vi.advanceTimersByTimeAsync(3000) })
      expect(await screen.findByText('Showing older data')).toBeInTheDocument()
      expect(screen.getByRole('heading', { level: 1, name: 'Fix it' })).toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })

  it('external sessions show the read-only note and no controls', async () => {
    current = detail({ origin: 'external' })
    renderSession()
    expect(await screen.findByRole('heading', { level: 1, name: 'Fix it' })).toBeInTheDocument()
    await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(1))
    await waitFor(() => expect(FakeWebSocket.instances[0].sent[0])
      .toEqual({ t: 'streams', chat: true }))
    expect(screen.getByRole('tab', { name: 'Chat' })).toHaveAttribute('aria-selected', 'true')
    expect(screen.queryByRole('tab', { name: 'Terminal' })).toBeNull()
    expect(screen.queryByRole('heading', { name: 'Controls' })).toBeNull()
    expect(screen.queryByLabelText('Message')).toBeNull()
    expect(screen.getAllByText(/Started outside the platform - read-only/)).toHaveLength(1)
  })

  it('opens one socket for a platform session, which has no Terminal tab', async () => {
    current = detail()
    renderSession()
    expect(await screen.findByRole('tab', { name: 'Chat' })).toBeInTheDocument()
    expect(screen.queryByRole('tab', { name: 'Terminal' })).toBeNull()
    expect(screen.queryByText('Terminal')).toBeNull()
    await waitFor(() => expect(FakeWebSocket.instances[0].sent[0])
      .toEqual({ t: 'streams', chat: true }))
    // The chat view asks for its stream on the same socket.
    await waitFor(() => expect(FakeWebSocket.instances[0].sent)
      .toContainEqual({ t: 'chat-resume', since: {} }))
    expect(FakeWebSocket.instances).toHaveLength(1)
  })

  it('stop asks before stopping', async () => {
    current = detail()
    renderSession()
    fireEvent.click(await screen.findByRole('button', { name: 'Session info' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Stop session' }))
    expect(posts('/stop')).toHaveLength(0)
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(posts('/stop')).toHaveLength(0)
    fireEvent.click(screen.getByRole('button', { name: 'Stop session' }))
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }))
    await waitFor(() => expect(posts('/stop')).toHaveLength(1))
    expect(posts('/stop')[0][0]).toBe('/_api/sessions/42/stop')
  })

  it("says a stop's outcome under the header once Session info is shut", async () => {
    current = detail()
    const answer = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => (url.includes('/commands/')
      ? new Response(JSON.stringify({ command: { id: 'c', type: 'stop', status: 'expired', detail: null } }))
      : answer(url, init)))
    renderSession()
    fireEvent.click(await screen.findByRole('button', { name: 'Session info' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Stop session' }))
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }))
    // Inside the sheet first, under the Actions it came from.
    const sheet = screen.getByRole('dialog', { name: 'Session info' })
    expect(await within(sheet).findByText('studio is unreachable - not done')).toBeInTheDocument()
    fireEvent.keyDown(sheet, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Session info' })).toBeNull())
    expect(screen.getByText('studio is unreachable - not done')).toBeInTheDocument()
  })

  it('resume pinned to an account sends account, never switch_to', async () => {
    current = detail({ state: 'ended', display_state: 'ended' })
    renderSession()
    fireEvent.click(await screen.findByRole('button', { name: 'Resume' }))
    fireEvent.change(await screen.findByLabelText('Account'), { target: { value: '2' } })
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'carry on' } })
    fireEvent.click(screen.getByRole('button', { name: 'Resume session' }))
    await waitFor(() => expect(posts('/resume')).toHaveLength(1))
    expect(posts('/resume')[0][0]).toBe('/_api/sessions/42/resume')
    expect(JSON.parse(posts('/resume')[0][1].body)).toEqual({
      model: 'opus', effort: 'high', permission_mode: 'auto', message: 'carry on', account: 2,
    })
  })

  it("the Resume dialog starts at the session's pin and keeps it", async () => {
    current = detail({ state: 'ended', display_state: 'ended', account: 1 })
    renderSession()
    fireEvent.click(await screen.findByRole('button', { name: 'Resume' }))
    expect(await screen.findByLabelText('Account')).toHaveValue('1')
    fireEvent.click(screen.getByRole('button', { name: 'Resume session' }))
    await waitFor(() => expect(posts('/resume')).toHaveLength(1))
    expect(JSON.parse(posts('/resume')[0][1].body)).toHaveProperty('account', 1)
  })

  it("the Mac's active account in the Resume dialog unpins with an explicit null", async () => {
    current = detail({ state: 'ended', display_state: 'ended', account: 1 })
    renderSession()
    fireEvent.click(await screen.findByRole('button', { name: 'Resume' }))
    fireEvent.change(await screen.findByLabelText('Account'), { target: { value: '' } })
    fireEvent.click(screen.getByRole('button', { name: 'Resume session' }))
    await waitFor(() => expect(posts('/resume')).toHaveLength(1))
    expect(JSON.parse(posts('/resume')[0][1].body)).toHaveProperty('account', null)
  })

  it('the Resume dialog of a one-account agent has no account choice and still sends the pin', async () => {
    current = detail({ agent: 'hermes', state: 'ended', display_state: 'ended', account: null })
    const answer = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => url === '/_api/machines'
      ? new Response(JSON.stringify({ machines: [{
        ...MACHINE,
        accounts: [{ agent: 'hermes', id: 1, label: 'nous', active: true, signed_in: true, usage: null }],
        agents: [{ ...MACHINE.agents[0], agent: 'hermes' }],
      }] }))
      : answer(url, init))
    renderSession()
    fireEvent.click(await screen.findByRole('button', { name: 'Resume' }))
    await screen.findByLabelText('Message')
    expect(screen.queryByLabelText('Account')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Resume session' }))
    await waitFor(() => expect(posts('/resume')).toHaveLength(1))
    expect(JSON.parse(posts('/resume')[0][1].body)).toHaveProperty('account', null)
  })

  it('a pin to an account the Mac no longer has shows the choice, so Resume can unpin', async () => {
    current = detail({ agent: 'hermes', state: 'ended', display_state: 'ended', account: 2 })
    const answer = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => url === '/_api/machines'
      ? new Response(JSON.stringify({ machines: [{
        ...MACHINE,
        accounts: [{ agent: 'hermes', id: 1, label: 'nous', active: true, signed_in: true, usage: null }],
        agents: [{ ...MACHINE.agents[0], agent: 'hermes' }],
      }] }))
      : answer(url, init))
    renderSession()
    fireEvent.click(await screen.findByRole('button', { name: 'Resume' }))
    fireEvent.change(await screen.findByLabelText('Account'), { target: { value: '' } })
    fireEvent.click(screen.getByRole('button', { name: 'Resume session' }))
    await waitFor(() => expect(posts('/resume')).toHaveLength(1))
    expect(JSON.parse(posts('/resume')[0][1].body)).toHaveProperty('account', null)
  })

  it("an unpinned session's Resume dialog starts at the Mac's active account", async () => {
    current = detail({ state: 'ended', display_state: 'ended', account: null })
    renderSession()
    fireEvent.click(await screen.findByRole('button', { name: 'Resume' }))
    expect(await screen.findByLabelText('Account')).toHaveValue('')
    fireEvent.click(screen.getByRole('button', { name: 'Resume session' }))
    await waitFor(() => expect(posts('/resume')).toHaveLength(1))
    expect(JSON.parse(posts('/resume')[0][1].body)).toHaveProperty('account', null)
  })

  describe('the usage limit', () => {
    const paused = (over: Partial<SessionDetail['session']> = {}) =>
      detail({ state: 'idle', display_state: 'idle', last_error: 'usage_limit', ...over })

    it("an unpinned session offers the Mac's other accounts, and a pick switches the Mac", async () => {
      current = paused({ account: null })
      renderSession()
      const notice = await screen.findByRole('region', { name: 'Usage limit reached' })
      expect(within(notice).queryByRole('button', { name: /#1/ })).toBeNull()
      fireEvent.click(within(notice).getByRole('button', { name: 'Continue as #2 - b@x' }))
      const dialog = screen.getByRole('dialog', { name: 'Switch studio to #2?' })
      expect(dialog).toHaveTextContent('Switching studio to #2 also switches its 1 other running sessions')
      fireEvent.click(within(dialog).getByRole('button', { name: 'Switch' }))
      await waitFor(() => expect(posts('/switch-account')).toHaveLength(1))
      expect(posts('/switch-account')[0][0]).toBe('/_api/machines/2/switch-account')
      expect(JSON.parse(posts('/switch-account')[0][1].body)).toEqual({ account: 2 })
      expect(await within(notice).findByText('studio is on #2 now - send a message to go on')).toBeInTheDocument()
      expect(posts('/stop')).toEqual([])
      expect(posts('/resume')).toEqual([])
    })

    it('a pinned session offers the other accounts, and a pick restarts it with that account', async () => {
      current = paused({ account: 2 })
      const answer = fetchMock.getMockImplementation()!
      fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
        // The stop ends the row, so the restart resumes at once.
        if (init?.method === 'POST' && url.endsWith('/stop')) current = paused({ account: 2, state: 'ended', display_state: 'ended' })
        return answer(url, init)
      })
      renderSession()
      const notice = await screen.findByRole('region', { name: 'Usage limit reached' })
      expect(within(notice).queryByRole('button', { name: /#2/ })).toBeNull()
      fireEvent.click(within(notice).getByRole('button', { name: 'Continue as #1 - a@x' }))
      const dialog = screen.getByRole('dialog', { name: 'Restart cs-42 as #1?' })
      expect(posts('/stop')).toEqual([])
      fireEvent.click(within(dialog).getByRole('button', { name: 'Restart' }))
      await waitFor(() => expect(posts('/resume')).toHaveLength(1))
      expect(JSON.parse(posts('/resume')[0][1].body)).toEqual({
        model: 'opus', effort: 'high', permission_mode: 'auto', account: 1,
      })
      expect(posts('/switch-account')).toEqual([])
    })

    it('a signed-out account is not offered to continue on', async () => {
      current = paused({ account: 2 })
      const answer = fetchMock.getMockImplementation()!
      fetchMock.mockImplementation(async (url: string, init?: RequestInit) => url === '/_api/machines'
        ? new Response(JSON.stringify({ machines: [{ ...MACHINE, accounts: [
          ...MACHINE.accounts,
          { agent: 'claude', id: 3, label: 'old', active: false, signed_in: false, usage: null },
        ] }] }))
        : answer(url, init))
      renderSession()
      const notice = await screen.findByRole('region', { name: 'Usage limit reached' })
      expect(within(notice).getByRole('button', { name: 'Continue as #1 - a@x' })).toBeInTheDocument()
      expect(within(notice).queryByRole('button', { name: /#3/ })).toBeNull()
    })

    it('a one-account agent shows no usage-limit choice of accounts', async () => {
      current = paused({ agent: 'codex', account: 2 })
      const answer = fetchMock.getMockImplementation()!
      fetchMock.mockImplementation(async (url: string, init?: RequestInit) => url === '/_api/machines'
        ? new Response(JSON.stringify({ machines: [{ ...MACHINE, accounts: [
          { agent: 'codex', id: 1, label: 'a', active: true, signed_in: true, usage: null },
        ] }] }))
        : answer(url, init))
      renderSession()
      await screen.findByRole('button', { name: 'Session info' })
      await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => u === '/_api/machines')).toBe(true))
      await new Promise((r) => setTimeout(r, 50))
      expect(screen.queryByRole('region', { name: 'Usage limit reached' })).toBeNull()
      expect(screen.queryByRole('button', { name: /^Continue as/ })).toBeNull()
    })

    it('a session with no usage limit shows no such notice', async () => {
      current = detail({ state: 'idle', display_state: 'idle', last_error: 'unknown' })
      renderSession()
      expect(await screen.findByRole('heading', { level: 1, name: 'Fix it' })).toBeInTheDocument()
      expect(screen.queryByRole('region', { name: 'Usage limit reached' })).toBeNull()
    })
  })

  it('opens on Chat at any width, and remembers the choice', async () => {
    current = detail()
    const store = stubStorage()
    agentAt('0.4.0')
    const selected = async (name: string) =>
      expect(await screen.findByRole('tab', { name })).toHaveAttribute('aria-selected', 'true')

    for (const narrow of [true, false]) {
      stubWidth(narrow)
      renderSession()
      await selected('Chat')
      cleanup()
    }
    expect(store.has('wm.session.tab')).toBe(false)

    // A Terminal choice stored by an older panel is no tab: Chat opens.
    store.set('wm.session.tab', 'terminal')
    renderSession()
    await selected('Chat')
    cleanup()

    // Storage that throws: Chat still opens.
    vi.stubGlobal('localStorage', {
      getItem: () => { throw new Error('denied') },
      setItem: () => { throw new Error('denied') },
    })
    renderSession()
    await selected('Chat')
  })

  it('the control strip sits below the chat tab for platform sessions', async () => {
    current = detail()
    stubWidth(true)
    renderSession()
    const chat = await screen.findByRole('tabpanel', { name: 'Chat' })
    const controls = screen.getByRole('heading', { name: 'Controls' })
    expect(chat.contains(controls)).toBe(false)
    expect(chat.compareDocumentPosition(controls) & Node.DOCUMENT_POSITION_FOLLOWING).toBeTruthy()
  })

  it('has no keyboard claim: the box is there at once', async () => {
    current = detail()
    renderSession()
    expect(await screen.findByLabelText('Message')).toBeEnabled()
    expect(screen.queryByRole('button', { name: /keyboard/i })).toBeNull()
  })

  it('an untitled session takes its title from the chat', async () => {
    current = detail({ title: null })
    renderSession()
    expect(await screen.findByRole('heading', { level: 1, name: 'cs-42' })).toBeInTheDocument()
    await waitFor(() => expect(FakeWebSocket.instances[0]?.onmessage).toBeTruthy())
    act(() => {
      FakeWebSocket.instances[0].onmessage!({ data: JSON.stringify({
        t: 'chat', items: [], facts: { title: 'Fix the flaky build' }, replay_done: true,
      }) })
    })
    expect(await screen.findByRole('heading', { level: 1, name: 'Fix the flaky build' })).toBeInTheDocument()
  })

  it.each([['running', true], ['idle', false]] as const)(
    'a tool call with no result counts its seconds in a %s session: %s',
    async (state, counts) => {
      current = detail({ state, display_state: state })
      // jsdom has no layout, so the real virtualizer would draw no row: this one draws all.
      const Screen = await sessionWith({
        '@tanstack/react-virtual': async (orig) => ({
          ...(await orig() as object),
          useVirtualizer: (opts: { count: number }) => ({
            getVirtualItems: () => Array.from({ length: opts.count }, (_, index) => ({
              index, key: index, start: index * 40, end: index * 40 + 40, size: 40, lane: 0,
            })),
            getTotalSize: () => opts.count * 40,
            measureElement: () => {},
            itemSizeCache: { get: () => 40 },
          }),
        }),
      })
      render(
        <MemoryRouter initialEntries={['/sessions/42']}>
          <Routes><Route path="/sessions/:id" element={<Screen />} /></Routes>
        </MemoryRouter>,
      )
      await waitFor(() => expect(FakeWebSocket.instances[0]?.onmessage).toBeTruthy())
      const item = {
        op: 'started', id: 't1', kind: 'tool', name: 'Bash', tool_kind: 'command', title: 'make test',
        input: { command: 'make test' }, detail: { command: 'make test' }, status: 'running',
        started_at: new Date(Date.now() - 5000).toISOString(),
      }
      act(() => {
        FakeWebSocket.instances[0].onmessage!({ data: JSON.stringify({ t: 'chat', items: [item], replay_done: true }) })
      })
      const chat = await screen.findByRole('tabpanel', { name: 'Chat' })
      const row = await waitFor(() => {
        const summary = chat.querySelector('summary')
        expect(summary).not.toBeNull()
        return summary!
      })
      expect(within(row).getByText('running')).toBeInTheDocument()
      if (counts) expect(within(row).getByText(/^\d+s$/)).toBeInTheDocument()
      else expect(within(row).queryByText(/^\d+s$/)).toBeNull()
    },
  )

  it.each([['0.8.0', true, true], ['0.8.0', false, false], ['0.7.0', true, false], [null, true, false]] as const)(
    "Fork from here on a prompt (agent %s, fork_at %s: %s) opens the Fork dialog, and core gets the prompt's uuid, never its text",
    async (version, forkAt, offered) => {
      current = detail({ agent_session_id: 's1', capabilities: { fork_at: forkAt } })
      agentAt(version)
      const Screen = await sessionWith({
        '@tanstack/react-virtual': async (orig) => ({
          ...(await orig() as object),
          useVirtualizer: (opts: { count: number }) => ({
            getVirtualItems: () => Array.from({ length: opts.count }, (_, index) => ({
              index, key: index, start: index * 40, end: index * 40 + 40, size: 40, lane: 0,
            })),
            getTotalSize: () => opts.count * 40,
            measureElement: () => {},
            itemSizeCache: { get: () => 40 },
          }),
        }),
      })
      render(
        <MemoryRouter initialEntries={['/sessions/42']}>
          <Routes><Route path="/sessions/:id" element={<Screen />} /></Routes>
        </MemoryRouter>,
      )
      await waitFor(() => expect(FakeWebSocket.instances[0]?.onmessage).toBeTruthy())
      const uuid = '1b4e28ba-2fa1-41d2-883f-0016d3cca427'
      const item = { op: 'started', id: uuid, kind: 'user', text: 'the secret plan', fork_at: uuid }
      act(() => {
        FakeWebSocket.instances[0].onmessage!({ data: JSON.stringify({ t: 'chat', items: [item], replay_done: true }) })
      })
      const chat = await screen.findByRole('tabpanel', { name: 'Chat' })
      if (!offered) {
        expect(await within(chat).findByRole('button', { name: 'Copy message' })).toBeInTheDocument()
        // the machine list arrives on its own poll: the key stays away after it too
        await waitFor(() => expect(fetchMock.mock.calls.some(([u]) => u === '/_api/machines')).toBe(true))
        expect(within(chat).queryByRole('button', { name: 'Fork from here' })).toBeNull()
        return
      }
      fireEvent.click(await within(chat).findByRole('button', { name: 'Fork from here' }))
      const dialog = await screen.findByRole('dialog', { name: 'Fork cs-42 from this message' })
      fireEvent.click(within(dialog).getByRole('button', { name: 'Start' }))
      await waitFor(() => expect(posts('/_api/sessions')).toHaveLength(1))
      const sent = posts('/_api/sessions')[0][1]!.body as string
      expect(JSON.parse(sent)).toMatchObject({ fork_from: 42, fork_at: uuid })
      expect(sent).not.toContain('the secret plan')
    },
  )

  it('a titled session keeps its own title', async () => {
    current = detail()
    renderSession()
    expect(await screen.findByRole('heading', { level: 1, name: 'Fix it' })).toBeInTheDocument()
    await waitFor(() => expect(FakeWebSocket.instances[0]?.onmessage).toBeTruthy())
    act(() => {
      FakeWebSocket.instances[0].onmessage!({ data: JSON.stringify({
        t: 'chat', items: [], facts: { title: 'Something else' }, replay_done: true,
      }) })
    })
    expect(screen.getByRole('heading', { level: 1, name: 'Fix it' })).toBeInTheDocument()
  })

  it('the title opens Session info and Escape returns focus to the info button', async () => {
    current = detail()
    renderSession()
    fireEvent.click(await screen.findByRole('button', { name: 'Fix it' }))
    const sheet = await screen.findByRole('dialog', { name: 'Session info' })
    expect(within(sheet).getByRole('region', { name: 'Session' })).toBeInTheDocument()
    const info = screen.getAllByRole('button', { name: 'Session info', hidden: true })
      .find((b) => b.hasAttribute('aria-expanded'))!
    expect(info).toHaveAttribute('aria-expanded', 'true')
    fireEvent.keyDown(sheet, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(info).toHaveFocus()
    expect(info).toHaveAttribute('aria-expanded', 'false')
  })

  it('from 1280 Session info is a column, open, and the info button closes it', async () => {
    current = detail()
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query === '(min-width: 1280px)',
      media: query, onchange: null,
      addListener: () => {}, removeListener: () => {},
      addEventListener: () => {}, removeEventListener: () => {}, dispatchEvent: () => false,
    }))
    renderSession()
    const column = await screen.findByRole('complementary', { name: 'Session details' })
    expect(within(column).getByRole('button', { name: 'Stop session' })).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).toBeNull()
    const info = screen.getByRole('button', { name: 'Session info' })
    expect(info).toHaveAttribute('aria-expanded', 'true')
    fireEvent.click(info)
    expect(screen.queryByRole('complementary', { name: 'Session details' })).toBeNull()
    expect(info).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(info)
    expect(screen.getByRole('complementary', { name: 'Session details' })).toBeInTheDocument()
  })

  it("an ended session's dock shows the ended line, Resume and the report preview", async () => {
    current = detail({
      state: 'ended', display_state: 'ended', end_reason: 'exited', ended_at: '2026-11-20T12:00:00Z',
      report: 'Released **0.2.1**.', report_status: 'done',
    })
    renderSession()
    const line = await screen.findByRole('heading', { level: 2, name: /^Ended/ })
    expect(line).toHaveTextContent('exited')
    const dock = screen.getByRole('region', { name: /^Ended/ })
    expect(dock).toContainElement(line)
    expect(within(dock).getByRole('button', { name: 'Resume' })).toBeInTheDocument()
    expect(within(dock).getByRole('heading', { level: 3, name: 'Report' })).toBeInTheDocument()
    expect(within(dock).getByText('0.2.1')).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Controls' })).toBeNull()
  })

  it('offers Continue in panel for an ended external session, and Session info has no Stop', async () => {
    current = detail({ origin: 'external', state: 'ended', display_state: 'ended' })
    renderSession()
    expect(await screen.findByRole('button', { name: 'Continue in panel' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Resume' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Session info' }))
    const sheet = await screen.findByRole('dialog', { name: 'Session info' })
    expect(within(sheet).queryByRole('button', { name: 'Stop session' })).toBeNull()
    expect(within(sheet).queryAllByRole('button', { name: /Resume|Continue in panel/ })).toHaveLength(0)
  })

  it('an ended external session continues in the panel through the Resume dialog', async () => {
    current = detail({ origin: 'external', state: 'ended', display_state: 'ended', account: null })
    renderSession()
    fireEvent.click(await screen.findByRole('button', { name: 'Continue in panel' }))
    const dialog = await screen.findByRole('dialog', { name: /^Continue in panel/ })
    expect(within(dialog).queryByText(/^Stops it in/)).toBeNull()
    expect(await within(dialog).findByLabelText('Account')).toHaveValue('')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Continue in panel' }))
    await waitFor(() => expect(posts('/resume')).toHaveLength(1))
    expect(JSON.parse(posts('/resume')[0][1].body)).toEqual({
      model: 'opus', effort: 'high', permission_mode: 'auto', account: null,
    })
  })

  describe('Continue in panel on a live external session', () => {
    const live = (over: Partial<SessionDetail['session']> = {}) =>
      detail({ origin: 'external', tmux_name: null, state: 'idle', display_state: 'idle', ...over })

    it('on an idle one warns and resumes', async () => {
      current = live({ runs_in: 'terminal' })
      renderSession()
      fireEvent.click(await screen.findByRole('button', { name: 'Continue in panel' }))
      const dialog = await screen.findByRole('dialog', { name: /^Continue in panel/ })
      expect(dialog).toHaveTextContent('Stops it in your terminal on studio')
      fireEvent.click(within(dialog).getByRole('button', { name: 'Continue in panel' }))
      await waitFor(() => expect(posts('/resume')).toHaveLength(1))
      expect(posts('/resume')[0][0]).toBe('/_api/sessions/42/resume')
      expect(JSON.parse(posts('/resume')[0][1].body)).toEqual({
        model: 'opus', effort: 'high', permission_mode: 'auto', account: 1,
      })
    })

    it('keeps a failure said once the row is no longer external', async () => {
      current = live()
      const base = fetchMock.getMockImplementation()!
      fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
        const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })
        if (url.includes('/commands/')) {
          return json({ command: { id: 'c', type: 'resume', status: 'failed', detail: 'could not stop it' } })
        }
        if (init?.method === 'POST' && url.endsWith('/resume')) {
          // core makes the row a platform one as the resume is posted
          current = detail({ state: 'starting', display_state: 'starting' })
          return json({ command_id: 'c' }, 201)
        }
        return base(url, init)
      })
      renderSession()
      fireEvent.click(await screen.findByRole('button', { name: 'Continue in panel' }))
      const dialog = await screen.findByRole('dialog', { name: /^Continue in panel/ })
      fireEvent.click(within(dialog).getByRole('button', { name: 'Continue in panel' }))
      expect(await screen.findByText('Failed: could not stop it')).toBeInTheDocument()
      await waitFor(() => expect(screen.queryByRole('button', { name: 'Continue in panel' })).toBeNull())
      expect(screen.getByText('Failed: could not stop it')).toBeInTheDocument()
    })

    it('is disabled in a turn and says when it is ready', async () => {
      current = live({ state: 'running', display_state: 'running' })
      renderSession()
      const button = await screen.findByRole('button', { name: 'Continue in panel' })
      expect(button).toBeDisabled()
      expect(screen.getByText('Once this turn ends')).toBeInTheDocument()
      fireEvent.click(button)
      expect(screen.queryByRole('dialog')).toBeNull()
    })

    it('is disabled while a dialog is open in the terminal', async () => {
      // an open dialog settles the session as needs_input with its marker
      current = live({
        state: 'needs_input', display_state: 'needs_input', needs_input_kind: 'permission',
        markers: [{ id: 5, kind: 'permission', request_id: null }],
      })
      renderSession()
      expect(await screen.findByRole('button', { name: 'Continue in panel' })).toBeDisabled()
      expect(screen.getByText('A dialog is open in the terminal on studio')).toBeInTheDocument()
    })

    it.each([
      ['desktop', 'Stops it in Claude Code Desktop on studio'],
      ['ide', 'Stops it in your IDE on studio'],
      [null, 'Stops it in your terminal on studio'],
    ] as const)('the wording follows runs_in %s', async (runsIn, line) => {
      current = live({ runs_in: runsIn })
      renderSession()
      fireEvent.click(await screen.findByRole('button', { name: 'Continue in panel' }))
      expect(await screen.findByRole('dialog', { name: /^Continue in panel/ })).toHaveTextContent(line)
    })
  })

  it('a handed-off row shows both commands beside Resume', async () => {
    const id = '3f1c2b7e-8a4d-4c55-9b0e-6d2f1a7c9e10'
    current = detail({
      state: 'ended', display_state: 'ended', end_reason: 'handed_off',
      ended_at: '2026-11-20T12:00:00Z', continue_command: `claude --resume ${id}`,
    })
    renderSession()
    const dock = await screen.findByRole('region', { name: /^Ended/ })
    expect(within(dock).getByText('Continued on studio')).toBeInTheDocument()
    expect(within(dock).getByText('/Users/me/app')).toBeInTheDocument()
    expect(within(dock).getByText('mooring continue 42')).toBeInTheDocument()
    expect(within(dock).getByText(`claude --resume ${id}`)).toBeInTheDocument()
    expect(within(dock).getByRole('button', { name: 'copy mooring continue' })).toBeInTheDocument()
    expect(within(dock).getByRole('button', { name: 'copy continue command' })).toBeInTheDocument()
    expect(within(dock).getByRole('button', { name: 'Resume' })).toBeInTheDocument()
    // The folder is shown beside the commands, never inside one.
    expect(dock.textContent).not.toMatch(/cd |&&/)
  })

  it('a handed-off row with no command shows only the mooring one', async () => {
    current = detail({
      state: 'ended', display_state: 'ended', end_reason: 'handed_off', continue_command: null,
    })
    renderSession()
    const dock = await screen.findByRole('region', { name: /^Ended/ })
    expect(within(dock).getByText('mooring continue 42')).toBeInTheDocument()
    expect(within(dock).queryByRole('button', { name: 'copy continue command' })).toBeNull()
  })

  it('other ended rows show no commands', async () => {
    current = detail({ state: 'ended', display_state: 'ended', end_reason: 'stopped' })
    renderSession()
    const dock = await screen.findByRole('region', { name: /^Ended/ })
    expect(within(dock).queryByText(/Continued on/)).toBeNull()
    expect(within(dock).queryByText(/mooring continue/)).toBeNull()
  })

  it('a pending handoff shows the banner', async () => {
    current = detail({ handoff_pending: true })
    renderSession()
    expect(await screen.findByText('Continues on studio once this turn ends')).toBeInTheDocument()
  })

  it('no banner without a pending handoff, and no Resume in platform text anywhere', async () => {
    current = detail({ origin: 'external', tmux_name: null, state: 'idle', display_state: 'idle' })
    renderSession()
    await screen.findByRole('button', { name: 'Continue in panel' })
    expect(screen.queryByText(/once this turn ends/)).toBeNull()
    expect(document.body.textContent).not.toMatch(/Resume in platform/)
    expect(screen.getByText(/Use Continue in panel to type here/)).toBeInTheDocument()
  })

  it('Stop session is rendered once', async () => {
    current = detail()
    renderSession()
    await screen.findByRole('heading', { level: 1, name: 'Fix it' })
    // Shut, the sheet renders nothing; open, it holds the one Stop.
    expect(screen.queryAllByRole('button', { name: 'Stop session' })).toHaveLength(0)
    fireEvent.click(screen.getByRole('button', { name: 'Session info' }))
    expect(await screen.findAllByRole('button', { name: 'Stop session' })).toHaveLength(1)
    cleanup()

    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query === '(min-width: 1280px)',
      media: query, onchange: null,
      addListener: () => {}, removeListener: () => {},
      addEventListener: () => {}, removeEventListener: () => {}, dispatchEvent: () => false,
    }))
    renderSession()
    await screen.findByRole('complementary', { name: 'Session details' })
    expect(screen.getAllByRole('button', { name: 'Stop session' })).toHaveLength(1)
  })

  it('opening a session marks it read', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      const store = stubStorage()
      store.set('wm.seen', JSON.stringify({ v: 1, since: '2026-11-20T09:00:00Z', ids: {} }))
      current = detail({ state: 'idle', display_state: 'idle', last_activity_at: '2026-11-20T11:00:00Z' })
      renderSession()
      await screen.findByRole('heading', { level: 1, name: 'Fix it' })
      const mark = () => (JSON.parse(store.get('wm.seen')!) as { ids: Record<string, string> }).ids['42']
      await waitFor(() => expect(mark()).toBe('2026-11-20T11:00:00Z'))

      // While it is open, each poll moves the mark to the newest activity.
      current = detail({ state: 'idle', display_state: 'idle', last_activity_at: '2026-11-20T11:05:00Z' })
      await act(async () => { await vi.advanceTimersByTimeAsync(3000) })
      await waitFor(() => expect(mark()).toBe('2026-11-20T11:05:00Z'))
    } finally {
      vi.useRealTimers()
    }
  })

  it('the tab value changes is remembered', async () => {
    current = detail()
    const store = stubStorage()
    stubWidth(false)
    const selected = async (name: string) =>
      expect(await screen.findByRole('tab', { name })).toHaveAttribute('aria-selected', 'true')
    agentAt('0.4.0')
    renderSession()
    fireEvent.mouseDown(await screen.findByRole('tab', { name: 'Changes' }), { button: 0 })
    await selected('Changes')
    expect(store.get('wm.session.tab')).toBe('changes')
    cleanup()

    renderSession()
    await selected('Changes')
    cleanup()

    // An ended session keeps Chat | Changes.
    current = detail({ state: 'ended', display_state: 'ended', ended_at: '2026-11-20T12:00:00Z' })
    renderSession()
    await selected('Changes')
    cleanup()

    // An agent below 0.4.0 has no Changes tab: the remembered one falls back,
    // and the update line says why.
    current = detail()
    agentAt('0.3.1')
    renderSession()
    await selected('Chat')
    await waitFor(() => expect(fetchMock.mock.calls.some(([url]) => url === '/_api/machines')).toBe(true))
    expect(screen.queryByRole('tab', { name: 'Changes' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Session info' }))
    expect(await screen.findByText(
      'Update the agent on studio for live mode switch, attachments, autocomplete and Changes',
    )).toBeInTheDocument()
  })

  it('a part outside the frame opens the Changes tab, the palette as well as Session info', async () => {
    current = detail()
    const store = stubStorage()
    stubWidth(false)
    agentAt('0.4.0')
    const Screen = await sessionWith({
      '@/components/SessionInfoExtras': async () => {
        const { useSessionTabs } = await import('@/components/SessionTabs')
        return {
          SessionInfoExtras: () => {
            const tabs = useSessionTabs()
            return <li><button type="button" onClick={() => tabs?.openTab('changes')}>info changes</button></li>
          },
        }
      },
    })
    // Like the palette: mounted beside the routes, not inside the frame.
    const { useSessionTabs } = await import('@/components/SessionTabs')
    function Palette() {
      const tabs = useSessionTabs()
      return <p>palette {tabs ? `${tabs.tab}:${tabs.available.join(',')}` : 'none'}
        <button type="button" onClick={() => tabs?.openTab('chat')}>palette chat</button></p>
    }
    render(
      <>
        <Palette />
        <MemoryRouter initialEntries={['/sessions/42']}>
          <Routes><Route path="/sessions/:id" element={<Screen />} /></Routes>
        </MemoryRouter>
      </>,
    )
    expect(await screen.findByText('palette chat:chat,changes')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Session info' }))
    fireEvent.click(await screen.findByRole('button', { name: 'info changes' }))
    // The sheet is modal: what is under it is hidden from the reader meanwhile.
    expect(await screen.findByRole('tab', { name: 'Changes', hidden: true })).toHaveAttribute('aria-selected', 'true')
    expect(screen.getByText('palette changes:chat,changes')).toBeInTheDocument()
    expect(store.get('wm.session.tab')).toBe('changes')
    fireEvent.click(screen.getByRole('button', { name: 'palette chat', hidden: true }))
    expect(await screen.findByRole('tab', { name: 'Chat', hidden: true })).toHaveAttribute('aria-selected', 'true')
    cleanup()
    // No session on screen: nothing to open.
    render(<Palette />)
    expect(screen.getByText('palette none')).toBeInTheDocument()
  })

  it('the ended dock has a place beside Resume for more actions', async () => {
    current = detail({ state: 'ended', display_state: 'ended', ended_at: '2026-11-20T12:00:00Z' })
    const Screen = await sessionWith({
      '@/components/SessionActions': async (orig) => ({
        ...(await orig() as object),
        EndedDockExtras: ({ session }: { session: { id: number } }) => <p>dock extras cs-{session.id}</p>,
      }),
    })
    render(
      <MemoryRouter initialEntries={['/sessions/42']}>
        <Routes><Route path="/sessions/:id" element={<Screen />} /></Routes>
      </MemoryRouter>,
    )
    expect(await screen.findByText('dock extras cs-42')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Resume' })).toBeInTheDocument()
  })

  it('an external session gets the part above the dock, with the gauge', async () => {
    current = detail({ origin: 'external', tmux_name: null })
    const Screen = await sessionWith({
      '@/components/composer/ComposerAbove': async () => ({
        ComposerAbove: ({ gauge }: { gauge: boolean }) => <p>above gauge={String(gauge)}</p>,
      }),
    })
    render(
      <MemoryRouter initialEntries={['/sessions/42']}>
        <Routes><Route path="/sessions/:id" element={<Screen />} /></Routes>
      </MemoryRouter>,
    )
    expect(await screen.findByText('above gauge=true')).toBeInTheDocument()
    expect(screen.queryByLabelText('Message')).toBeNull()
  })

  it('the ended dock archives the session beside Resume', async () => {
    current = detail({ state: 'ended', display_state: 'ended', ended_at: '2026-11-20T12:00:00Z' })
    renderSession()
    const dock = await screen.findByRole('region', { name: /^Ended/ })
    fireEvent.click(within(dock).getByRole('button', { name: 'Archive' }))
    await waitFor(() => expect(posts('/sessions/42/archive')).toHaveLength(1))
    expect(within(dock).getByRole('button', { name: 'Resume' })).toBeInTheDocument()
    cleanup()

    // A live session has no ended dock, so nothing to archive.
    current = detail()
    renderSession()
    await screen.findByRole('heading', { level: 1, name: 'Fix it' })
    expect(screen.queryByRole('button', { name: 'Archive' })).toBeNull()
  })

  it("Session info's Archive and the dock's say the same: one row, one refresh", async () => {
    current = detail({ state: 'ended', display_state: 'ended', ended_at: '2026-11-20T12:00:00Z' })
    const base = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      const flip = /\/(un)?archive$/.exec(String(url))
      if (init?.method === 'POST' && flip) {
        current = { ...current, session: { ...current.session, archived_at: flip[1] ? null : '2026-11-21T09:00:00Z' } }
        return new Response(JSON.stringify({ session: current.session }))
      }
      return base(url, init)
    })
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query === '(min-width: 1280px)',
      media: query, onchange: null,
      addListener: () => {}, removeListener: () => {},
      addEventListener: () => {}, removeEventListener: () => {}, dispatchEvent: () => false,
    }))
    renderSession()
    const column = await screen.findByRole('complementary', { name: 'Session details' })
    const dock = await screen.findByRole('region', { name: /^Ended/ })
    // Archived from Session info: the dock follows at once, not at the next poll.
    fireEvent.click(within(column).getByRole('button', { name: 'Archive' }))
    expect(await within(dock).findByRole('button', { name: 'Unarchive' })).toBeInTheDocument()
    expect(within(column).getByRole('button', { name: 'Unarchive' })).toBeInTheDocument()
    // Unarchived from the dock: Session info follows.
    fireEvent.click(within(dock).getByRole('button', { name: 'Unarchive' }))
    expect(await within(column).findByRole('button', { name: 'Archive' })).toBeInTheDocument()
    expect(within(dock).getByRole('button', { name: 'Archive' })).toBeInTheDocument()
  })

  it('below 1280 the Changes item in Session info opens the tab and closes the sheet', async () => {
    current = detail()
    agentAt('0.4.0')
    renderSession()
    fireEvent.click(await screen.findByRole('button', { name: 'Session info' }))
    const sheet = await screen.findByRole('dialog', { name: 'Session info' })
    fireEvent.click(within(sheet).getByRole('button', { name: 'Changes' }))
    await waitFor(() => expect(screen.queryByRole('dialog', { name: 'Session info' })).toBeNull())
    expect(screen.getByRole('tab', { name: 'Changes' })).toHaveAttribute('aria-selected', 'true')
  })

  it("a removed worktree says so and Resume is refused with core's text", async () => {
    current = detail({
      state: 'ended', display_state: 'ended', ended_at: '2026-11-20T12:00:00Z',
      worktree: {
        path: '/Users/me/app/.claude/worktrees/cs-42', branch: 'wm/cs-42', repo: '/Users/me/app',
        removed_at: '2026-11-21T09:00:00Z',
      },
    })
    const base = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) =>
      String(url).endsWith('/resume')
        ? new Response(JSON.stringify({ detail: 'Its worktree was removed - Duplicate it instead' }), { status: 409 })
        : base(url, init))
    renderSession()
    fireEvent.click(await screen.findByRole('button', { name: 'Resume' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Resume session' }))
    expect(await screen.findByText('Its worktree was removed - Duplicate it instead')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Session info' }))
    const sheet = await screen.findByRole('dialog', { name: 'Session info' })
    expect(within(sheet).getByText('Worktree removed')).toBeInTheDocument()
    expect(within(sheet).getByRole('link', { name: 'Duplicate' })).toHaveAttribute('href', '/new?duplicate=42')
  })

  it('the Changes tab lists what the Mac answers', async () => {
    current = detail()
    stubStorage()
    stubWidth(false)
    agentAt('0.4.0')
    const base = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) =>
      url === '/_api/sessions/42/changes'
        ? new Response(JSON.stringify({
          repo: '/Users/me/app', branch: 'main', head: 'x', truncated: false,
          files: [{ path: 'src/a.ts', status: 'M', added: 2, removed: 1, binary: false }],
        }))
        : base(url, init))
    renderSession()
    fireEvent.mouseDown(await screen.findByRole('tab', { name: 'Changes' }), { button: 0 })
    expect(await screen.findByText('1 file, +2 -1')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /src\/a\.ts/ })).toBeInTheDocument()
  })

  it('an effort restart outlives the dock swap: its progress and a refused resume show under the header', async () => {
    current = detail({ state: 'idle', display_state: 'idle' })
    agentAt('0.4.0')
    const base = fetchMock.getMockImplementation()!
    let refuse: (r: Response) => void = () => {}
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (init?.method === 'POST' && url.endsWith('/stop')) {
        // The stop ends the row, as the agent's exit report would.
        current = detail({ state: 'ended', display_state: 'ended', end_reason: 'stopped', ended_at: '2026-11-20T12:00:00Z' })
      }
      if (init?.method === 'POST' && url.endsWith('/resume')) return new Promise<Response>((resolve) => { refuse = resolve })
      return base(url, init)
    })
    renderSession()
    await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(1))
    const ws = FakeWebSocket.instances[0]
    await waitFor(() => expect(ws.readyState).toBe(1))
    const chip = await screen.findByRole('button', { name: /^Model:/ })
    fireEvent.keyDown(chip, { key: 'Enter' })
    fireEvent.click(within(screen.getByRole('menu')).getByRole('menuitemradio', { name: 'Max' }))
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Restart' }))
    // The row ended: the composer is gone, the ended dock is up, and the
    // restart is still said - with no second Resume on offer meanwhile.
    await waitFor(() => expect(posts('/resume')).toHaveLength(1))
    await waitFor(() => expect(screen.queryByLabelText('Message')).toBeNull())
    expect(screen.getByText('Restarting at Max effort...')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Resume' })).toBeDisabled()
    expect(JSON.parse(posts('/resume')[0][1].body)).toEqual({ model: 'opus', effort: 'max', permission_mode: 'auto' })
    await act(async () => {
      refuse(new Response(JSON.stringify({ detail: 'Its worktree was removed - Duplicate it instead' }), { status: 409 }))
    })
    expect(await screen.findByText('Its worktree was removed - Duplicate it instead')).toBeInTheDocument()
    expect(screen.queryByText('Restarting at Max effort...')).toBeNull()
    expect(screen.getByRole('button', { name: 'Resume' })).toBeEnabled()
  })

  it("a refused restart's note goes once the owner resumes: it is about nothing then", async () => {
    current = detail({ state: 'idle', display_state: 'idle' })
    agentAt('0.4.0')
    const base = fetchMock.getMockImplementation()!
    let resumes = 0
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => {
      if (init?.method === 'POST' && url.endsWith('/stop')) {
        current = detail({ state: 'ended', display_state: 'ended', end_reason: 'stopped', ended_at: '2026-11-20T12:00:00Z' })
      }
      if (init?.method === 'POST' && url.endsWith('/resume')) {
        resumes += 1
        if (resumes === 1) {
          return new Response(JSON.stringify({ detail: 'Its worktree is being removed - try again in a minute' }), { status: 409 })
        }
        current = detail({ state: 'starting', display_state: 'starting', generation: 4 })
        return new Response(JSON.stringify({ command_id: 'c' }), { status: 201 })
      }
      return base(url, init)
    })
    renderSession()
    await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(1))
    const ws = FakeWebSocket.instances[0]
    await waitFor(() => expect(ws.readyState).toBe(1))
    fireEvent.keyDown(await screen.findByRole('button', { name: /^Model:/ }), { key: 'Enter' })
    fireEvent.click(within(screen.getByRole('menu')).getByRole('menuitemradio', { name: 'Max' }))
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Restart' }))
    const note = 'Its worktree is being removed - try again in a minute'
    expect(await screen.findByText(note)).toBeInTheDocument()
    // A minute later the owner resumes from the ended dock.
    fireEvent.click(await screen.findByRole('button', { name: 'Resume' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Resume session' }))
    await waitFor(() => expect(resumes).toBe(2))
    await waitFor(() => expect(screen.queryByText(note)).toBeNull())
  })

  it("an external session's dock clears the home indicator", async () => {
    current = detail({ origin: 'external', tmux_name: null })
    const Screen = await sessionWith({
      '@/components/composer/ComposerAbove': async () => ({
        ComposerAbove: () => <p>above</p>,
      }),
    })
    render(
      <MemoryRouter initialEntries={['/sessions/42']}>
        <Routes><Route path="/sessions/:id" element={<Screen />} /></Routes>
      </MemoryRouter>,
    )
    const above = await screen.findByText('above')
    expect(above.closest('.pb-safe')).not.toBeNull()
  })
})
