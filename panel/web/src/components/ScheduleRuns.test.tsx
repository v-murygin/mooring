import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import type { Schedule, ScheduleDetail, ScheduleRun } from '@/api/schedules'
import { ScheduleRuns } from './ScheduleRuns'

const SCHEDULE: Schedule = {
  id: 1, name: 'Morning triage', machine_id: 4, cwd: '/work/app', prompt: 'triage the inbox', title: null,
  agent: 'claude', model: 'opus', effort: 'high', permission_mode: 'auto', account: null, worktree: false,
  recurrence: { kind: 'daily', time: '09:00', days: [] }, tz: 'America/New_York',
  anchor_at: '2026-11-01T00:00:00Z', overlap: 'skip', catch_up_minutes: 720, enabled: true,
  next_run_at: '2026-11-23T14:00:00Z', created_by: 'panel', created_at: '2026-11-01T00:00:00Z',
  updated_at: '2026-11-01T00:00:00Z', machine_name: 'studio', describe: 'Every day at 09:00',
  last_run: null,
}

const run = (id: number, over: Partial<ScheduleRun>): ScheduleRun => ({
  id, schedule_id: 1, due_at: `2026-11-${10 + id}T14:00:00Z`, manual: false, status: 'started', reason: null,
  session_id: null, created_at: '2026-11-01T00:00:00Z', updated_at: '2026-11-01T00:00:00Z',
  display_state: null, ...over,
})

const RUNS = [
  run(5, { status: 'waiting', reason: 'offline' }),
  run(4, { status: 'started', session_id: 42, display_state: 'running', manual: true }),
  run(3, { status: 'missed', reason: 'studio stayed offline' }),
  run(2, { status: 'skipped', reason: 'previous run cs-40 still running' }),
  run(1, { status: 'failed', reason: 'studio was removed - the schedule is paused' }),
]

const detail = (over: Partial<Schedule> = {}, runs = RUNS): ScheduleDetail => ({
  schedule: { ...SCHEDULE, ...over }, runs, upcoming: ['2026-11-23T14:00:00Z', '2026-11-24T14:00:00Z'],
})

function reply(body: unknown, status = 200) {
  return new Response(status === 204 ? null : JSON.stringify(body), { status })
}

function stub(answer: (url: string, init?: RequestInit) => Response) {
  const fetchMock = vi.fn().mockImplementation(async (url: string, init?: RequestInit) => answer(url, init))
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

const calls = (m: ReturnType<typeof vi.fn>, method: string) =>
  m.mock.calls.filter(([, i]) => i?.method === method).map(([u, i]) => [u, i.body ? JSON.parse(String(i.body)) : null])

function renderRuns(d: ScheduleDetail, onChanged = vi.fn()) {
  render(
    <MemoryRouter initialEntries={['/schedules/1']}>
      <Routes>
        <Route path="/schedules/1" element={<ScheduleRuns detail={d} onChanged={onChanged} />} />
        <Route path="/schedules" element={<p>the list</p>} />
      </Routes>
    </MemoryRouter>,
  )
  return onChanged
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('ScheduleRuns', () => {
  it('runs show status words and session links', () => {
    stub(() => reply({}, 404))
    renderRuns(detail())
    const runs = screen.getByRole('region', { name: 'Runs' })
    const rows = within(runs).getAllByRole('listitem')
    expect(rows).toHaveLength(5)
    expect(rows[0]).toHaveTextContent('Sun Nov 15 09:00')
    expect(screen.getByText('Times are New York time')).toBeInTheDocument()
    expect(screen.getByText(
      'Next (New York time): Mon Nov 23 09:00, Tue Nov 24 09:00',
    )).toBeInTheDocument()
    // A 44 px target on a touch screen: it is the way to the run's session.
    expect(within(rows[1]).getByRole('link')).toHaveClass('coarse:min-h-11')
    expect(rows[0]).toHaveTextContent('waiting')
    expect(rows[0]).toHaveTextContent('waiting for studio')
    expect(rows[1]).toHaveTextContent('started')
    expect(rows[1]).toHaveTextContent('manual')
    expect(within(rows[1]).getByRole('link', { name: 'cs-42 running' })).toHaveAttribute('href', '/sessions/42')
    expect(rows[2]).toHaveTextContent('missed')
    expect(rows[2]).toHaveTextContent('studio stayed offline')
    expect(rows[3]).toHaveTextContent('skipped')
    expect(rows[4]).toHaveTextContent('failed')
    // The word carries the tone; only runs with a session have a link.
    expect(within(rows[2]).getByText('missed')).toHaveClass('text-st-bad')
    expect(within(rows[1]).getByText('started')).toHaveClass('text-st-good')
    expect(within(runs).getAllByRole('link')).toHaveLength(1)
  })

  it('no runs yet says so', () => {
    stub(() => reply({}, 404))
    renderRuns(detail({}, []))
    expect(screen.getByText('No runs yet')).toBeInTheDocument()
  })

  it('Run now confirms', async () => {
    const fetchMock = stub((url) => (url === '/_api/schedules/1/run'
      ? reply({ run_id: 9, session_id: 420 }, 201) : reply({}, 404)))
    const onChanged = renderRuns(detail())
    fireEvent.click(screen.getByRole('button', { name: 'Run now' }))
    const dialog = screen.getByRole('dialog', { name: 'Start Morning triage now on studio?' })
    expect(calls(fetchMock, 'POST')).toEqual([])
    fireEvent.click(within(dialog).getByRole('button', { name: 'Start now' }))
    await waitFor(() => expect(calls(fetchMock, 'POST')).toEqual([['/_api/schedules/1/run', {}]]))
    expect(await screen.findByRole('link', { name: 'Started cs-420' })).toHaveAttribute('href', '/sessions/420')
    expect(onChanged).toHaveBeenCalled()
  })

  it("Run now on an offline machine shows core's words", async () => {
    stub(() => reply({ detail: 'studio is offline' }, 409))
    renderRuns(detail())
    fireEvent.click(screen.getByRole('button', { name: 'Run now' }))
    fireEvent.click(screen.getByRole('button', { name: 'Start now' }))
    expect(await screen.findByText('studio is offline')).toBeInTheDocument()
  })

  it('Cancel starts nothing', () => {
    const fetchMock = stub(() => reply({}, 404))
    renderRuns(detail())
    fireEvent.click(screen.getByRole('button', { name: 'Run now' }))
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(fetchMock).not.toHaveBeenCalled()
  })

  it('Pause sends only enabled: false, Resume only enabled: true', async () => {
    const fetchMock = stub((_url, init) => reply({ schedule: { ...SCHEDULE, ...JSON.parse(String(init?.body)) } }))
    const onChanged = renderRuns(detail())
    fireEvent.click(screen.getByRole('button', { name: 'Pause' }))
    await waitFor(() => expect(calls(fetchMock, 'PATCH')).toEqual([['/_api/schedules/1', { enabled: false }]]))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
    cleanup()
    renderRuns(detail({ enabled: false, next_run_at: null }))
    expect(screen.getByText('Paused')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Resume' }))
    await waitFor(() => expect(calls(fetchMock, 'PATCH')[1]).toEqual(['/_api/schedules/1', { enabled: true }]))
  })

  it('a once that has run is finished, not paused', () => {
    stub(() => reply({}, 404))
    renderRuns(detail({
      enabled: false, next_run_at: null, recurrence: { kind: 'once', date: '2026-11-14', time: '09:00' },
      last_run: { status: 'started', due_at: RUNS[1].due_at, session_id: 42, reason: null },
    }, RUNS.slice(1)))
    expect(screen.getByText('Finished')).toBeInTheDocument()
    expect(screen.queryByText('Paused')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Resume' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Pause' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Run now' })).toBeInTheDocument()
  })

  it("runs read the schedule's own clock", () => {
    stub(() => reply({}, 404))
    renderRuns({
      ...detail({ tz: 'Europe/Berlin' }, [run(1, { due_at: '2026-11-20T08:00:00Z' })]),
      upcoming: ['2026-11-23T08:00:00Z'],
    })
    expect(screen.getByRole('region', { name: 'Runs' })).toHaveTextContent('Fri Nov 20 09:00')
    expect(screen.getByText('Times are Berlin time')).toBeInTheDocument()
    expect(screen.getByText('Next (Berlin time): Mon Nov 23 09:00')).toBeInTheDocument()
  })

  it('a once run by hand before its time and then paused is paused, not finished', () => {
    stub(() => reply({}, 404))
    // Its time is still ahead (a fixed far date, so the test does not age).
    renderRuns(detail({
      enabled: false, next_run_at: null, recurrence: { kind: 'once', date: '2099-11-30', time: '09:00' },
      last_run: { status: 'started', due_at: '2026-11-21T15:00:00Z', session_id: 42, reason: null },
    }, [run(1, { due_at: '2026-11-21T15:00:00Z', manual: true, session_id: 42 })]))
    expect(screen.getByText('Paused')).toBeInTheDocument()
    expect(screen.queryByText('Finished')).toBeNull()
  })

  it('a once paused before its time is finished once the time has passed, as Telegram says', () => {
    stub(() => reply({}, 404))
    renderRuns(detail({
      enabled: false, next_run_at: null, recurrence: { kind: 'once', date: '2026-11-14', time: '09:00' },
      last_run: null,
    }, []))
    expect(screen.getByText('Finished')).toBeInTheDocument()
    expect(screen.queryByText('Paused')).toBeNull()
  })

  it('Delete confirms', async () => {
    const fetchMock = stub((_url, init) => (init?.method === 'DELETE' ? reply(null, 204) : reply({}, 404)))
    renderRuns(detail())
    fireEvent.click(screen.getByRole('button', { name: 'Delete' }))
    const dialog = screen.getByRole('dialog', { name: 'Delete Morning triage?' })
    expect(dialog).toHaveTextContent('Its past runs stay in the sessions list.')
    expect(calls(fetchMock, 'DELETE')).toEqual([])
    fireEvent.click(within(dialog).getByRole('button', { name: 'Delete' }))
    await waitFor(() => expect(calls(fetchMock, 'DELETE')).toEqual([['/_api/schedules/1', null]]))
    expect(await screen.findByText('the list')).toBeInTheDocument()
  })
})
