import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'

import { Shell } from './Shell'

// The browser's WebSocket, narrow enough for `lib/shellSocket.ts`; the frames are the protocol
// reference's machine shell section. The real socket and the xterm under it are both used: this is the page.
class MockSocket {
  static instances: MockSocket[] = []
  static readonly CONNECTING = 0
  static readonly OPEN = 1
  static readonly CLOSING = 2
  static readonly CLOSED = 3

  readyState = MockSocket.CONNECTING
  sent: Array<Record<string, unknown>> = []
  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onerror: (() => void) | null = null
  onmessage: ((ev: { data: unknown }) => void) | null = null

  constructor(readonly url: string) {
    MockSocket.instances.push(this)
  }

  send(data: string) {
    this.sent.push(JSON.parse(data))
  }

  close() {
    if (this.readyState === MockSocket.CLOSED) return
    this.readyState = MockSocket.CLOSED
    this.onclose?.()
  }

  open() {
    this.readyState = MockSocket.OPEN
    act(() => this.onopen?.())
  }

  serverSends(frame: unknown) {
    act(() => this.onmessage?.({ data: JSON.stringify(frame) }))
  }
}

const last = () => MockSocket.instances[MockSocket.instances.length - 1]

const machine = {
  id: 3, name: 'studio', online: true, last_seen_at: new Date().toISOString(),
  agent_version: 'v0.1.0', cswap_version: null, roots: null, accounts: null, agents: null,
  recent_folders: null, has_watchdog: false, non_ended_sessions: 0,
}

function Where() {
  const location = useLocation()
  return <p data-testid="where">{location.pathname}{location.search}</p>
}

function coarse(matches: boolean) {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: matches && query.includes('pointer: coarse'),
    media: query,
    addListener: () => {},
    removeListener: () => {},
    addEventListener: () => {},
    removeEventListener: () => {},
  }))
}

function renderShell() {
  return render(
    <MemoryRouter initialEntries={['/machines/3/shell']}>
      <Routes>
        <Route path="/machines/:id/shell" element={<Shell />} />
        <Route path="/machines" element={<p>The machines</p>} />
      </Routes>
      <Where />
    </MemoryRouter>,
  )
}

beforeEach(() => {
  vi.stubGlobal('WebSocket', MockSocket)
  vi.stubGlobal('fetch', vi.fn().mockImplementation(async (url: string) => (
    url === '/_api/machines'
      ? new Response(JSON.stringify({ machines: [machine] }), { status: 200 })
      : new Response('{}', { status: 200 })
  )))
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  MockSocket.instances = []
})

describe('Shell', () => {
  it('titles the bar with the machine, says what the shell is and opens the socket', async () => {
    renderShell()
    expect(await screen.findByRole('heading', { level: 1, name: 'Shell · studio' })).toBeInTheDocument()
    expect(screen.getByText(
      'Runs as you on studio. Closes 5 minutes after you leave this page, or after 15 minutes without typing.',
    )).toBeInTheDocument()
    expect(MockSocket.instances).toHaveLength(1)
    expect(last().url).toMatch(/\/ws\/shell\/3$/)
  })

  it('goes back to the machine', async () => {
    renderShell()
    const back = await screen.findByRole('link', { name: 'Machine' })
    expect(back).toHaveAttribute('href', '/machines?machine=3')
  })

  it('shows no notice while the shell is open', async () => {
    renderShell()
    await screen.findByRole('heading', { level: 1, name: 'Shell · studio' })
    last().open()
    last().serverSends({ t: 'opened' })
    expect(screen.queryByRole('alert')).toBeNull()
    expect(screen.queryByRole('status')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Open again' })).toBeNull()
  })

  it.each([
    ['taken', 'Opened in another tab.', 'status'],
    ['idle', 'Closed after 15 minutes without typing.', 'status'],
    ['exited', 'The shell exited.', 'status'],
    ['offline', 'studio is offline or the connection dropped.', 'alert'],
    ['timeout', 'studio did not answer. Update its agent.', 'alert'],
    ['closed', 'Closed.', 'status'],
    ['failed', 'tmux refused to start the shell on studio.', 'alert'],
  ])('%s says "%s" and offers Open again, unless it is closed', async (reason, text, role) => {
    renderShell()
    await screen.findByRole('heading', { level: 1, name: 'Shell · studio' })
    last().open()
    last().serverSends({ t: 'closed', reason })
    expect(screen.getByRole(role)).toHaveTextContent(text)
    if (reason === 'closed') expect(screen.queryByRole('button', { name: 'Open again' })).toBeNull()
    else expect(screen.getByRole('button', { name: 'Open again' })).toBeInTheDocument()
  })

  it('disabled names the switch and has no Open again', async () => {
    renderShell()
    await screen.findByRole('heading', { level: 1, name: 'Shell · studio' })
    last().open()
    last().serverSends({ t: 'closed', reason: 'disabled' })
    expect(screen.getByRole('alert')).toHaveTextContent(
      'The shell is turned off on studio: machine_shell = false in its config.toml.',
    )
    expect(screen.queryByRole('button', { name: 'Open again' })).toBeNull()
  })

  it('a socket that drops is offline', async () => {
    renderShell()
    await screen.findByRole('heading', { level: 1, name: 'Shell · studio' })
    last().open()
    act(() => last().close())
    expect(screen.getByRole('alert')).toHaveTextContent('studio is offline or the connection dropped.')
  })

  it('a reason it does not know still says the shell closed, with Open again', async () => {
    renderShell()
    await screen.findByRole('heading', { level: 1, name: 'Shell · studio' })
    last().open()
    last().serverSends({ t: 'closed', reason: 'bad_frame' })
    expect(screen.getByRole('alert')).toHaveTextContent('The shell connection failed.')
    expect(screen.getByRole('button', { name: 'Open again' })).toBeInTheDocument()
  })

  it('a refused input says so, keeps the shell open, and Open again clears it', async () => {
    renderShell()
    await screen.findByRole('heading', { level: 1, name: 'Shell · studio' })
    last().open()
    last().serverSends({ t: 'opened' })
    last().serverSends({ t: 'error', reason: 'too_long' })
    expect(screen.getByRole('alert')).toHaveTextContent('Input too long - not sent.')
    expect(screen.queryByRole('button', { name: 'Open again' })).toBeNull()
    last().serverSends({ t: 'closed', reason: 'idle' })
    fireEvent.click(screen.getByRole('button', { name: 'Open again' }))
    expect(screen.queryByText('Input too long - not sent.')).toBeNull()
  })

  it('any other refusal says the input was not sent', async () => {
    renderShell()
    await screen.findByRole('heading', { level: 1, name: 'Shell · studio' })
    last().open()
    last().serverSends({ t: 'opened' })
    last().serverSends({ t: 'error', reason: 'bad_frame' })
    expect(screen.getByRole('alert')).toHaveTextContent('Input not sent.')
  })

  it('Open again opens a new socket and clears the notice', async () => {
    renderShell()
    await screen.findByRole('heading', { level: 1, name: 'Shell · studio' })
    last().open()
    last().serverSends({ t: 'closed', reason: 'idle' })
    fireEvent.click(screen.getByRole('button', { name: 'Open again' }))
    expect(MockSocket.instances).toHaveLength(2)
    expect(screen.queryByRole('status')).toBeNull()
    last().open()
    expect(last().sent[0]).toMatchObject({ t: 'open' })
  })

  it('Close sends close and goes back to the machine', async () => {
    renderShell()
    await screen.findByRole('heading', { level: 1, name: 'Shell · studio' })
    const ws = last()
    ws.open()
    ws.serverSends({ t: 'opened' })
    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    expect(ws.sent).toContainEqual({ t: 'close' })
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent('/machines?machine=3'))
  })

  it('leaving the page detaches without a close', async () => {
    const view = renderShell()
    await screen.findByRole('heading', { level: 1, name: 'Shell · studio' })
    const ws = last()
    ws.open()
    view.unmount()
    expect(ws.sent.filter((f) => f.t === 'close')).toEqual([])
    expect(ws.readyState).toBe(MockSocket.CLOSED)
  })

  it('has no key row with a fine pointer', async () => {
    coarse(false)
    renderShell()
    await screen.findByRole('heading', { level: 1, name: 'Shell · studio' })
    expect(screen.queryByRole('button', { name: 'Ctrl-C' })).toBeNull()
  })

  it('the key row on a touch screen sends Up and Ctrl-C as bytes', async () => {
    coarse(true)
    renderShell()
    await screen.findByRole('heading', { level: 1, name: 'Shell · studio' })
    const ws = last()
    ws.open()
    ws.serverSends({ t: 'opened' })
    fireEvent.click(screen.getByRole('button', { name: 'Up' }))
    fireEvent.click(screen.getByRole('button', { name: 'Ctrl-C' }))
    expect(ws.sent).toContainEqual({ t: 'in', data: '\x1b[A' })
    expect(ws.sent).toContainEqual({ t: 'in', data: '\x03' })
  })

  it('the keys are off once the shell is closed', async () => {
    coarse(true)
    renderShell()
    await screen.findByRole('heading', { level: 1, name: 'Shell · studio' })
    last().open()
    last().serverSends({ t: 'closed', reason: 'exited' })
    expect(screen.getByRole('button', { name: 'Ctrl-C' })).toBeDisabled()
  })
})
