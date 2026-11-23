import { afterEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'

import { ApiError } from '@/api/client'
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
    if (url === '/_api/join-requests') return reply({ requests: [] })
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

function Where() {
  const location = useLocation()
  return <p data-testid="where">{location.pathname}{location.search}</p>
}

// The list links to `?machine=<id>`, the detail links back and History's
// Continue navigates, so the screen renders inside a router at a given URL.
const renderMachines = (url = '/machines') => render(
  <MemoryRouter initialEntries={[url]}>
    <Routes><Route path="/machines" element={<><Machines /><Where /></>} /></Routes>
  </MemoryRouter>,
)

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('Machines', () => {
  it('an empty fleet says so and offers Add machine, not a list', async () => {
    const fetchMock = stub()
    fetchMock.mockImplementation(async (url: string) => (
      url === '/_api/machines' ? reply({ machines: [] }) : reply({})
    ))
    renderMachines()
    expect(await screen.findByText(/No machines yet/)).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Add machine' })).toHaveLength(1)
    expect(screen.queryByRole('link', { name: 'studio' })).toBeNull()
  })

  it('core failing shows the banner and neither a list nor the empty state', async () => {
    const fetchMock = stub()
    fetchMock.mockImplementation(async () => reply({ detail: 'down' }, 502))
    renderMachines()
    expect(await screen.findByText('core is not answering')).toBeInTheDocument()
    expect(screen.queryByText(/No machines yet/)).toBeNull()
    expect(screen.queryByRole('link', { name: 'studio' })).toBeNull()
  })

  it('a rejected panel token shows the misconfigured banner', async () => {
    const fetchMock = stub()
    fetchMock.mockImplementation(async () => reply({ detail: 'x' }, 503))
    renderMachines()
    expect(await screen.findByText('Panel misconfigured')).toBeInTheDocument()
    expect(screen.queryByText(/No machines yet/)).toBeNull()
  })

  it('a failed refresh keeps the list and says it is older data', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      const fetchMock = stub()
      renderMachines()
      expect(await screen.findByRole('link', { name: 'studio' })).toBeInTheDocument()
      fetchMock.mockImplementation(async () => { throw new ApiError('error', 502) })
      await act(async () => { await vi.advanceTimersByTimeAsync(15_000) })
      expect(await screen.findByText('Showing older data')).toBeInTheDocument()
      expect(screen.getByRole('link', { name: 'studio' })).toBeInTheDocument()
    } finally {
      vi.useRealTimers()
    }
  })

  it('the list links each machine to its detail', async () => {
    stub()
    renderMachines()
    const studio = await screen.findByRole('link', { name: 'studio' })
    expect(studio).toHaveAttribute('href', '/machines?machine=4')
    expect(screen.getByRole('link', { name: 'laptop' })).toHaveAttribute('href', '/machines?machine=5')
    expect(screen.getByRole('heading', { level: 1, name: 'Machines' })).toBeInTheDocument()
    // The row's subtitle carries the online state, the running count and the heartbeat.
    expect(studio).toHaveAccessibleDescription(/^online · 2 running · heartbeat/)
    fireEvent.click(studio)
    expect(await screen.findByRole('heading', { level: 1, name: 'studio' })).toBeInTheDocument()
    expect(screen.getByTestId('where')).toHaveTextContent('/machines?machine=4')
    fireEvent.click(screen.getByRole('link', { name: 'Machines' }))
    expect(await screen.findByRole('link', { name: 'laptop' })).toBeInTheDocument()
    expect(screen.getByTestId('where')).toHaveTextContent(/^\/machines$/)
  })

  it('an unknown machine id shows the list with a notice', async () => {
    stub()
    renderMachines('/machines?machine=99')
    expect(await screen.findByRole('link', { name: 'studio' })).toBeInTheDocument()
    expect(screen.getByRole('alert')).toHaveTextContent('No machine 99 in the list. It may have been removed.')
  })

  it('watchdog section only with has_watchdog', async () => {
    const fetchMock = stub()
    renderMachines('/machines?machine=4')
    expect(await screen.findByRole('heading', { name: 'Watchdog' })).toBeInTheDocument()
    cleanup()
    renderMachines('/machines?machine=5')
    await screen.findByRole('heading', { level: 1, name: 'laptop' })
    expect(screen.queryByRole('heading', { name: 'Watchdog' })).toBeNull()
    const urls = fetchMock.mock.calls.map(([u]) => u)
    expect(urls).toContain('/_api/machines/4/watchdog')
    expect(urls).not.toContain('/_api/machines/5/watchdog')
  })

  it('draws accounts, usage and the cswap auto state', async () => {
    stub()
    renderMachines('/machines?machine=4')
    await screen.findByRole('heading', { level: 1, name: 'studio' })
    const accounts = screen.getByRole('region', { name: 'Accounts' })
    expect(within(accounts).getByText('a@x')).toBeInTheDocument()
    expect(within(accounts).getByText('12%')).toBeInTheDocument()
    expect(within(accounts).getByText('40%')).toBeInTheDocument()
    expect(within(accounts).getByText('work')).toBeInTheDocument()
    expect(within(accounts).getByText('cswap 0.29.0 · auto not running')).toBeInTheDocument()
    cleanup()
    renderMachines('/machines?machine=5')
    await screen.findByRole('heading', { level: 1, name: 'laptop' })
    expect(within(screen.getByRole('region', { name: 'Accounts' })).getByText('No account report yet'))
      .toBeInTheDocument()
  })

  it('remove confirms with the token sentence first, then goes back to the list', async () => {
    const fetchMock = stub()
    renderMachines('/machines?machine=5')
    await screen.findByRole('heading', { level: 1, name: 'laptop' })
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }))
    expect(screen.getByText("Removes this machine's token. Its sessions stay in the list.")).toBeInTheDocument()
    expect(fetchMock.mock.calls.some(([, i]) => i?.method === 'DELETE')).toBe(false)
    fireEvent.click(screen.getByRole('button', { name: 'Remove machine' }))
    await waitFor(() =>
      expect(fetchMock.mock.calls.some(([u, i]) => u === '/_api/machines/5' && i?.method === 'DELETE')).toBe(true))
    await waitFor(() => expect(screen.getByTestId('where')).toHaveTextContent(/^\/machines$/))
  })

  it('rename lives in the header and sends a PATCH', async () => {
    const fetchMock = stub()
    renderMachines('/machines?machine=5')
    await screen.findByRole('heading', { level: 1, name: 'laptop' })
    expect(screen.getByRole('heading', { level: 2, name: 'laptop' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Rename' }))
    fireEvent.change(screen.getByLabelText('Machine name'), { target: { value: 'air' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => {
      const patch = fetchMock.mock.calls.find(([, i]) => i?.method === 'PATCH')
      expect(patch?.[0]).toBe('/_api/machines/5')
      expect(JSON.parse(patch?.[1].body)).toEqual({ name: 'air' })
    })
  })

  it('Details has no Rename row', async () => {
    stub()
    renderMachines('/machines?machine=5')
    await screen.findByRole('heading', { level: 1, name: 'laptop' })
    const details = screen.getByRole('region', { name: 'Details' })
    expect(within(details).queryByRole('button', { name: 'Rename' })).toBeNull()
    expect(within(details).getByRole('button', { name: 'Remove' })).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'Rename' })).toHaveLength(1)
  })

  it('the machine page draws Past conversations once while the clock re-renders it', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      stub()
      renderMachines('/machines?machine=4')
      await screen.findByRole('heading', { level: 1, name: 'studio' })
      await act(async () => { await vi.advanceTimersByTimeAsync(5_000) })
      expect(screen.getAllByRole('button', { name: 'Show past conversations' })).toHaveLength(1)
    } finally {
      vi.useRealTimers()
    }
  })

  it('past conversations open on request', async () => {
    const fetchMock = stub()
    renderMachines('/machines?machine=4')
    await screen.findByRole('heading', { level: 1, name: 'studio' })
    // History is asked for only when it is opened: the Mac scans its transcripts.
    const historyCalls = () => fetchMock.mock.calls.filter(([u]) => String(u).endsWith('/history'))
    expect(historyCalls()).toHaveLength(0)
    const past = screen.getByRole('region', { name: 'Past conversations' })
    fireEvent.click(within(past).getByRole('button', { name: 'Show past conversations' }))
    expect(await within(past).findByText('Old talk')).toBeInTheDocument()
    expect(within(past).getByRole('button', { name: 'Continue Old talk' })).toBeInTheDocument()
    expect(historyCalls().map(([u]) => u)).toEqual(['/_api/machines/4/history'])
  })

  it('details and sessions show the agent, cswap, roots, heartbeat and the running count', async () => {
    stub()
    renderMachines('/machines?machine=4')
    await screen.findByRole('heading', { level: 1, name: 'studio' })
    const sessions = screen.getByRole('region', { name: 'Sessions' })
    expect(within(sessions).getByText('Running sessions').closest('li')).toHaveTextContent('2')
    const details = screen.getByRole('region', { name: 'Details' })
    expect(within(details).getByText('Agent version').closest('li')).toHaveTextContent('v0.1.0')
    expect(within(details).getByText('cswap').closest('li')).toHaveTextContent('0.29.0')
    expect(within(details).getByText('~/Development')).toBeInTheDocument()
    expect(within(details).getByText('Heartbeat').closest('li')?.querySelector('time')).not.toBeNull()
    expect(screen.getByText(/^heartbeat/)).toBeInTheDocument()
    expect(screen.getByText('online')).toBeInTheDocument()
  })

  it('usage is a meter per window and Switch keeps its long name', async () => {
    stub()
    renderMachines('/machines?machine=4')
    await screen.findByRole('heading', { level: 1, name: 'studio' })
    expect(screen.getByRole('meter', { name: '5 h usage' })).toHaveAttribute('aria-valuenow', '12')
    expect(screen.getByRole('meter', { name: '7 d usage' })).toHaveAttribute('aria-valuenow', '40')
    const sw = screen.getByRole('button', { name: 'Switch to #2 - work' })
    expect(sw).toHaveTextContent(/^Switch$/)
  })

  it('Remove is a quiet row in the bad colour, the filled one is the confirm', async () => {
    stub()
    renderMachines('/machines?machine=5')
    await screen.findByRole('heading', { level: 1, name: 'laptop' })
    const remove = screen.getByRole('button', { name: 'Remove' })
    expect(remove.className).not.toContain('bg-destructive')
    expect(within(remove).getByText('Remove').className).toContain('text-st-bad')
    fireEvent.click(remove)
    expect(screen.getByRole('button', { name: 'Remove machine' }).className).toContain('bg-destructive')
  })

  it('an offline machine shows the offline help at the top of its detail', async () => {
    machines.push({ ...base, id: 6, name: 'mini', online: false, has_watchdog: false })
    try {
      stub()
      renderMachines('/machines?machine=6')
      expect(await screen.findByText(/mini is offline/)).toBeInTheDocument()
      cleanup()
      renderMachines('/machines?machine=4')
      await screen.findAllByText('studio')
      expect(screen.queryByText(/is offline/)).toBeNull()
    } finally {
      machines.pop()
    }
  })
})
