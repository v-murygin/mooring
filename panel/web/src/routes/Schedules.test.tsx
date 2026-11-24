import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import type { Schedule } from '@/api/schedules'
import { Schedules } from './Schedules'

const NEXT = '2026-11-23T14:00:00Z'

function schedule(over: Partial<Schedule> = {}): Schedule {
  return {
    id: 1, name: 'Morning triage', machine_id: 4, cwd: '/work/app', prompt: 'triage the inbox', title: null,
    model: 'opus', effort: 'high', permission_mode: 'auto', switch_to: null, worktree: false,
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

function renderList() {
  return render(
    <MemoryRouter initialEntries={['/schedules']}>
      <Routes>
        <Route path="/schedules" element={<Schedules />} />
        <Route path="/schedules/new" element={<p>the form</p>} />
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
  })
})
