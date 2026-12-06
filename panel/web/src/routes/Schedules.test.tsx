import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'

import type { Schedule } from '@/api/schedules'
import { SchedulePage, Schedules } from './Schedules'

const NEXT = '2026-11-23T14:00:00Z'

function schedule(over: Partial<Schedule> = {}): Schedule {
  return {
    id: 1, name: 'Morning triage', machine_id: 4, cwd: '/work/app', prompt: 'triage the inbox', title: null,
    agent: 'claude', model: 'opus', effort: 'high', permission_mode: 'auto', account: null, worktree: false,
    recurrence: { kind: 'daily', time: '09:00', days: [1, 2, 3, 4, 5] }, tz: 'America/New_York',
    anchor_at: '2026-11-01T00:00:00Z', overlap: 'skip', catch_up_minutes: 720, enabled: true,
    next_run_at: NEXT, created_by: 'panel', created_at: '2026-11-01T00:00:00Z',
    updated_at: '2026-11-01T00:00:00Z', machine_name: 'studio', describe: 'Weekdays at 09:00',
    last_run: { status: 'started', due_at: '2026-11-20T14:00:00Z', session_id: 42, reason: null },
    ...over,
  }
}

const LIST = [
  schedule(),
  schedule({
    id: 2, name: 'Monthly audit', cwd: '/work/deps', enabled: false, next_run_at: null,
    recurrence: { kind: 'monthly', day: 1, time: '09:00' }, describe: 'Monthly on day 1 at 09:00',
    last_run: { status: 'missed', due_at: '2026-11-01T14:00:00Z', session_id: null, reason: 'studio stayed offline' },
  }),
  schedule({
    // 08:00Z is 09:00 in Berlin: the list reads the schedule's own clock.
    id: 4, name: 'Berlin sync', tz: 'Europe/Berlin', next_run_at: '2026-11-23T08:00:00Z',
    describe: 'Weekdays at 09:00 (Berlin)',
  }),
  schedule({
    id: 3, name: 'Release notes', enabled: false, next_run_at: null,
    recurrence: { kind: 'once', date: '2026-11-19', time: '09:00' }, describe: 'Once on Thu Nov 19 at 09:00',
  }),
]

function reply(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status })
}

function stub(rows: Schedule[] = LIST) {
  const fetchMock = vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
    if (url === '/_api/schedules' && !init?.method) return reply({ schedules: rows })
    const m = /^\/_api\/schedules\/(\d+)$/.exec(url)
    if (m && init?.method === 'PATCH') {
      const row = rows.find((s) => s.id === Number(m[1]))!
      return reply({ schedule: { ...row, ...JSON.parse(String(init.body)) } })
    }
    return reply({ detail: 'no stub' }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

const patches = (m: ReturnType<typeof vi.fn>) => m.mock.calls
  .filter(([, i]) => i?.method === 'PATCH')
  .map(([u, i]) => [u, JSON.parse(String(i.body))])

/** The query the screen keeps in the URL, printed beside it. */
function Search() {
  return <output aria-label="search">{useLocation().search}</output>
}

function renderList(entry = '/schedules') {
  return render(
    <MemoryRouter initialEntries={[entry]}>
      <Routes>
        <Route path="/schedules" element={<><Schedules /><Search /></>} />
        <Route path="/schedules/new" element={<p>the form</p>} />
        <Route path="/schedules/:id" element={<SchedulePage />} />
      </Routes>
    </MemoryRouter>,
  )
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('Schedules', () => {
  it('lists with describe, next run and paused', async () => {
    stub()
    renderList()
    expect(screen.getByRole('heading', { level: 1, name: 'Schedules' })).toBeInTheDocument()
    const link = await screen.findByRole('link', { name: 'Morning triage' })
    expect(link).toHaveAttribute('href', '/schedules/1')
    const row = link.closest('li')!
    expect(row).toHaveTextContent('Weekdays at 09:00')
    expect(row).toHaveTextContent('studio')
    expect(row).toHaveTextContent('app')
    expect(row).toHaveTextContent('next Mon 09:00')
    expect(within(row).getByText('last run started')).toHaveClass('sr-only')

    const paused = screen.getByRole('link', { name: 'Monthly audit' }).closest('li')!
    expect(paused).toHaveTextContent('Paused')
    expect(within(paused).getByText('last run missed')).toBeInTheDocument()

    // A once that has run is finished, not paused.
    const done = screen.getByRole('link', { name: 'Release notes' }).closest('li')!
    expect(done).toHaveTextContent('Finished')
    expect(done).not.toHaveTextContent('Paused')
    expect(within(done).queryByRole('switch')).toBeNull()

    expect(screen.getByRole('link', { name: 'Berlin sync' }).closest('li')).toHaveTextContent('next Mon 09:00')

    expect(screen.getByRole('link', { name: 'New schedule' })).toHaveAttribute('href', '/schedules/new')
  })

  it('the switch pauses and resumes', async () => {
    const fetchMock = stub()
    renderList()
    const on = await screen.findByRole('switch', { name: 'Enabled Morning triage' })
    expect(on).toHaveAttribute('aria-checked', 'true')
    fireEvent.click(on)
    await waitFor(() => expect(patches(fetchMock)).toEqual([['/_api/schedules/1', { enabled: false }]]))

    const off = screen.getByRole('switch', { name: 'Enabled Monthly audit' })
    expect(off).toHaveAttribute('aria-checked', 'false')
    fireEvent.click(off)
    await waitFor(() => expect(patches(fetchMock)).toHaveLength(2))
    expect(patches(fetchMock)[1]).toEqual(['/_api/schedules/2', { enabled: true }])
  })

  it("a refused switch says core's words", async () => {
    const fetchMock = stub()
    fetchMock.mockImplementation(async (_url: string, init?: RequestInit) => (
      init?.method === 'PATCH' ? reply({ detail: 'That time has passed' }, 400) : reply({ schedules: LIST })
    ))
    renderList()
    fireEvent.click(await screen.findByRole('switch', { name: 'Enabled Monthly audit' }))
    expect(await screen.findByText('That time has passed')).toBeInTheDocument()
  })

  it('empty state', async () => {
    stub([])
    renderList()
    expect(await screen.findByText('No schedules yet')).toBeInTheDocument()
    // The empty state carries the one New schedule link.
    expect(screen.getAllByRole('link', { name: 'New schedule' })).toHaveLength(1)
    // Nothing to filter: no filter and no "match" wording.
    expect(screen.queryByRole('group', { name: 'Schedules to show' })).toBeNull()
    expect(screen.queryByText('No schedules match')).toBeNull()
  })
})

// Two Macs: studio (4) and mini (6). Release notes is a once whose time has
// passed (finished); Hotfix check is a once still waiting for its Mac (on).
const TWO_MACS = [
  ...LIST,
  schedule({
    id: 5, name: 'Hotfix check', machine_id: 6, machine_name: 'mini', enabled: false, next_run_at: null,
    recurrence: { kind: 'once', date: '2026-11-19', time: '10:00' }, describe: 'Once on Thu Nov 19 at 10:00',
    last_run: { status: 'waiting', due_at: '2026-11-19T15:00:00Z', session_id: null, reason: 'offline' },
  }),
  schedule({
    id: 6, name: 'Nightly backup', machine_id: 6, machine_name: 'mini', enabled: false, next_run_at: null,
    describe: 'Every day at 02:00',
  }),
]

/** The names of the rows on screen, in order: each row's link is named by its title. */
const listed = () => screen.queryAllByRole('listitem').map((li) => {
  const link = within(li).getByRole('link')
  return document.getElementById(link.getAttribute('aria-labelledby')!)!.textContent
})
const segment = (name: string) => within(screen.getByRole('group', { name: 'Schedules to show' })).getByRole('button', { name })

/** A core whose list answers what the switches set. */
function stubLive(rows: Schedule[]) {
  const live = rows.map((r) => ({ ...r }))
  const fetchMock = vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
    if (url === '/_api/schedules' && !init?.method) return reply({ schedules: live })
    const m = /^\/_api\/schedules\/(\d+)$/.exec(url)
    if (m && init?.method === 'PATCH') {
      const row = live.find((s) => s.id === Number(m[1]))!
      Object.assign(row, JSON.parse(String(init.body)))
      return reply({ schedule: row })
    }
    return reply({ detail: 'no stub' }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

describe('Schedules - filter', () => {
  it('each segment shows its own rows and is kept in the URL', async () => {
    stub(TWO_MACS)
    renderList()
    await screen.findByRole('link', { name: 'Morning triage' })
    expect(listed()).toHaveLength(6)
    expect(segment('All')).toHaveAttribute('aria-pressed', 'true')

    fireEvent.click(segment('On'))
    expect(segment('On')).toHaveAttribute('aria-pressed', 'true')
    expect(listed()).toEqual(['Morning triage', 'Berlin sync', 'Hotfix check'])
    expect(screen.getByLabelText('search')).toHaveTextContent('?state=on')

    fireEvent.click(segment('Paused'))
    expect(listed()).toEqual(['Monthly audit', 'Nightly backup'])

    fireEvent.click(segment('Finished'))
    expect(listed()).toEqual(['Release notes'])

    fireEvent.click(segment('All'))
    expect(listed()).toHaveLength(6)
    expect(screen.getByLabelText('search')).toBeEmptyDOMElement()
  })

  it('the machine select shows only when the rows span two machines, and narrows them', async () => {
    stub()
    renderList()
    await screen.findByRole('link', { name: 'Morning triage' })
    expect(screen.queryByLabelText('Machine')).toBeNull()
    cleanup()

    stub(TWO_MACS)
    renderList()
    await screen.findByRole('link', { name: 'Morning triage' })
    const select = screen.getByLabelText('Machine')
    expect(within(select).getAllByRole('option').map((o) => o.textContent)).toEqual(['All machines', 'mini', 'studio'])
    fireEvent.change(select, { target: { value: '6' } })
    expect(listed()).toEqual(['Hotfix check', 'Nightly backup'])
    expect(screen.getByLabelText('search')).toHaveTextContent('?machine=6')
    // The two filters add up.
    fireEvent.click(segment('Paused'))
    expect(listed()).toEqual(['Nightly backup'])
  })

  it('reads the filter from the URL', async () => {
    stub(TWO_MACS)
    renderList('/schedules?state=paused&machine=4')
    await screen.findByRole('link', { name: 'Monthly audit' })
    expect(listed()).toEqual(['Monthly audit'])
    expect(segment('Paused')).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByLabelText('Machine')).toHaveValue('4')
  })

  it('a filter that hides every row says so, and Show all clears it', async () => {
    stub(TWO_MACS)
    renderList('/schedules?state=finished&machine=6')
    expect(await screen.findByText('No schedules match')).toBeInTheDocument()
    expect(screen.queryByText('No schedules yet')).toBeNull()
    expect(listed()).toEqual([])
    fireEvent.click(screen.getByRole('button', { name: 'Show all' }))
    expect(listed()).toHaveLength(6)
    expect(screen.getByLabelText('search')).toBeEmptyDOMElement()
    expect(segment('All')).toHaveAttribute('aria-pressed', 'true')
    // The button left with the empty state; the focus is on the filter, not lost.
    expect(segment('All')).toHaveFocus()
    expect(screen.getByLabelText('Machine')).toHaveValue('')
  })

  it('a row switched out of the filter stays, with its focus, until the filter changes', async () => {
    const fetchMock = stubLive(TWO_MACS)
    renderList('/schedules?state=paused')
    const resume = await screen.findByRole('switch', { name: 'Enabled Monthly audit' })
    resume.focus()
    fireEvent.click(resume)
    await waitFor(() => expect(patches(fetchMock)).toEqual([['/_api/schedules/2', { enabled: true }]]))
    await waitFor(() => expect(screen.getByRole('switch', { name: 'Enabled Monthly audit' }))
      .toHaveAttribute('aria-checked', 'true'))
    expect(listed()).toEqual(['Monthly audit', 'Nightly backup'])
    expect(screen.getByRole('switch', { name: 'Enabled Monthly audit' })).toHaveFocus()

    fireEvent.click(segment('On'))
    expect(listed()).toContain('Monthly audit')
    fireEvent.click(segment('Paused'))
    expect(listed()).toEqual(['Nightly backup'])
  })

  it("a schedule's back link returns to the list with its filter", async () => {
    stub(TWO_MACS)
    renderList('/schedules?state=paused&machine=4')
    fireEvent.click(await screen.findByRole('link', { name: 'Monthly audit' }))
    const back = await screen.findByRole('link', { name: 'Schedules' })
    expect(back).toHaveAttribute('href', '/schedules?state=paused&machine=4')
    fireEvent.click(back)
    await screen.findByRole('link', { name: 'Monthly audit' })
    expect(listed()).toEqual(['Monthly audit'])
    expect(screen.getByLabelText('search')).toHaveTextContent('?state=paused&machine=4')
  })

  it('a schedule opened from nowhere goes back to the whole list', async () => {
    stub(TWO_MACS)
    renderList('/schedules/2')
    expect(await screen.findByRole('link', { name: 'Schedules' })).toHaveAttribute('href', '/schedules')
  })

  it('once the rows are in, a machine none of them names leaves the URL', async () => {
    stub(TWO_MACS)
    renderList('/schedules?state=paused&machine=99')
    await screen.findByRole('link', { name: 'Monthly audit' })
    await waitFor(() => expect(screen.getByLabelText('search').textContent).toBe('?state=paused'))
    expect(listed()).toEqual(['Monthly audit', 'Nightly backup'])
  })
})
