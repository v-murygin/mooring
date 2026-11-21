import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import { Machines } from './Machines'

const base = {
  online: true, last_seen_at: new Date().toISOString(), agent_version: 'v0.1.0', cswap_version: '0.29.0',
  cswap_auto: false, roots: ['~/Development'], recent_folders: null, non_ended_sessions: 2,
  accounts: {
    active: 1, auto_running: false,
    accounts: [
      { number: 1, email: 'a@x', alias: null, active: true, login_expires_at: null,
        usage: { fiveHour: { pct: 12 }, sevenDay: { pct: 40 } } },
      { number: 2, email: 'b@x', alias: 'work', active: false, login_expires_at: null, usage: null },
    ],
  },
}
const machines = [
  { ...base, id: 4, name: 'studio', has_watchdog: true },
  { ...base, id: 5, name: 'laptop', has_watchdog: false, cswap_auto: null, accounts: null },
]
const wdStatus = { heartbeat: null, commands: [], events: [], pending_ttl_seconds: 600 }

function reply(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status })
}

function stub() {
  const fetchMock = vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
    if (url === '/_api/machines') return reply({ machines })
    if (url.endsWith('/watchdog')) return reply(wdStatus)
    if (url === '/_api/machines/4/history') {
      return reply({ items: [{ claude_session_id: 'c1', cwd: '/work/a', title: 'Old talk', last_at: null }] })
    }
    if (init?.method === 'DELETE') return reply({}, 200)
    return reply({})
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

// The History tab's Continue navigates, so the screen renders inside a router.
const renderMachines = () => render(<MemoryRouter><Machines /></MemoryRouter>)

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('Machines', () => {
  it('watchdog section only with has_watchdog', async () => {
    const fetchMock = stub()
    renderMachines()
    await screen.findByText('laptop')
    expect(screen.getAllByRole('heading', { name: 'Watchdog' })).toHaveLength(1)
    const urls = fetchMock.mock.calls.map(([u]) => u)
    expect(urls).toContain('/_api/machines/4/watchdog')
    expect(urls).not.toContain('/_api/machines/5/watchdog')
  })

  it('draws accounts, usage and the cswap auto state', async () => {
    stub()
    renderMachines()
    await screen.findByText('studio')
    expect(screen.getByText('a@x')).toBeInTheDocument()
    expect(screen.getByText('12%')).toBeInTheDocument()
    expect(screen.getByText('40%')).toBeInTheDocument()
    expect(screen.getByText('work')).toBeInTheDocument()
    expect(screen.getByText('No account report yet')).toBeInTheDocument()
  })

  it('remove confirms with the token sentence first', async () => {
    const fetchMock = stub()
    renderMachines()
    await screen.findByText('laptop')
    fireEvent.click(screen.getAllByRole('button', { name: 'Remove' })[1])
    expect(screen.getByText("Removes this machine's token. Its sessions stay in the list.")).toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([, i]) => i?.method === 'DELETE')).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Remove machine' }))
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([u, i]) => u === '/_api/machines/5' && i?.method === 'DELETE')).toBe(true))
  })

  it('each machine has a History tab', async () => {
    const fetchMock = stub()
    renderMachines()
    await screen.findByText('studio')
    const cards = screen.getAllByRole('listitem').filter((li) => li.querySelector('h2'))
    expect(cards).toHaveLength(2)
    for (const card of cards) {
      expect(within(card).getByRole('tab', { name: 'Details' })).toHaveAttribute('aria-selected', 'true')
      expect(within(card).getByRole('tab', { name: 'History' })).toBeInTheDocument()
    }
    // History is asked for only when its tab opens: the Mac scans its transcripts.
    const historyCalls = () => fetchMock.mock.calls.filter(([u]) => String(u).endsWith('/history'))
    expect(historyCalls()).toHaveLength(0)
    fireEvent.mouseDown(within(cards[0]).getByRole('tab', { name: 'History' }), { button: 0 })
    expect(await within(cards[0]).findByText('Old talk')).toBeInTheDocument()
    expect(historyCalls().map(([u]) => u)).toEqual(['/_api/machines/4/history'])
    expect(within(cards[0]).queryByText('Last heartbeat')).toBeNull()
    expect(within(cards[1]).getByText('Last heartbeat')).toBeInTheDocument()
  })
})
