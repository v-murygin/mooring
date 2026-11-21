import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import type { SessionDetail } from '@/api/sessions'

// Radix Select does not answer fireEvent in jsdom (DESIGN.md 7.2), so the
// account choice is a native select here, with the same props.
vi.mock('@/components/AccountSwitch', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/components/AccountSwitch')>()),
  AccountSelect: ({ value, onChange }: { value: number | null; onChange: (n: number) => void }) => (
    <select aria-label="Account" value={value ?? 1} onChange={(e) => onChange(Number(e.target.value))}>
      <option value="1">Keep #1</option>
      <option value="2">#2</option>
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
      state: 'running', display_state: 'running', needs_input_kind: null, markers: [],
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
  cswap_version: null, cswap_auto: false, roots: null, recent_folders: null, has_watchdog: false,
  non_ended_sessions: 1,
  accounts: {
    active: 1, auto_running: false,
    accounts: [
      { number: 1, email: 'a@x', alias: null, active: true, usage: null, login_expires_at: null },
      { number: 2, email: 'b@x', alias: null, active: false, usage: null, login_expires_at: null },
    ],
  },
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

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  FakeWebSocket.instances = []
})

function renderSession() {
  render(
    <MemoryRouter initialEntries={['/sessions/42']}>
      <Routes><Route path="/sessions/:id" element={<Session />} /></Routes>
    </MemoryRouter>,
  )
}

describe('Session', () => {
  it('Terminal tab hidden for external sessions', async () => {
    current = detail({ origin: 'external' })
    renderSession()
    expect(await screen.findByRole('heading', { level: 1, name: 'Fix it' })).toBeInTheDocument()
    await waitFor(() => expect(FakeWebSocket.instances).toHaveLength(1))
    await waitFor(() => expect(FakeWebSocket.instances[0].sent[0])
      .toEqual({ t: 'streams', terminal: false, chat: false }))
    expect(screen.queryByRole('tab', { name: 'Terminal' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Claim keyboard' })).toBeNull()
    expect(screen.getByText(/Started outside the platform - read-only/)).toBeInTheDocument()
  })

  it('opens one socket with the terminal for a platform session', async () => {
    current = detail()
    renderSession()
    expect(await screen.findByRole('tab', { name: 'Terminal' })).toBeInTheDocument()
    await waitFor(() => expect(FakeWebSocket.instances[0].sent[0])
      .toEqual({ t: 'streams', terminal: true, chat: false }))
    expect(FakeWebSocket.instances).toHaveLength(1)
  })

  it('stop asks before stopping', async () => {
    current = detail()
    renderSession()
    fireEvent.click(await screen.findByRole('button', { name: 'Stop session' }))
    expect(posts('/stop')).toHaveLength(0)
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(posts('/stop')).toHaveLength(0)
    fireEvent.click(screen.getByRole('button', { name: 'Stop session' }))
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }))
    await waitFor(() => expect(posts('/stop')).toHaveLength(1))
    expect(posts('/stop')[0][0]).toBe('/_api/sessions/42/stop')
  })

  it('resume with another account sends switch_to', async () => {
    current = detail({ state: 'ended', display_state: 'ended' })
    renderSession()
    fireEvent.click(await screen.findByRole('button', { name: 'Resume' }))
    fireEvent.change(await screen.findByLabelText('Account'), { target: { value: '2' } })
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'carry on' } })
    fireEvent.click(screen.getByRole('button', { name: 'Resume session' }))
    await waitFor(() => expect(posts('/resume')).toHaveLength(1))
    expect(posts('/resume')[0][0]).toBe('/_api/sessions/42/resume')
    expect(JSON.parse(posts('/resume')[0][1].body)).toEqual({
      model: 'opus', effort: 'high', permission_mode: 'auto', message: 'carry on', switch_to: 2,
    })
  })
})
