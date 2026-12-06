import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import type { Schedule } from '@/api/schedules'
import { ScheduleForm } from './ScheduleForm'

const accounts = [
  { agent: 'claude', id: 1, label: 'a@x', active: true, signed_in: true, usage: null },
  { agent: 'claude', id: 2, label: 'work', active: false, signed_in: true, usage: null },
  { agent: 'codex', id: 1, label: 'me@example.com', active: true, signed_in: true, usage: null },
  { agent: 'codex', id: 2, label: 'Codex 2', active: false, signed_in: true, usage: null },
]
const EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max']
const agents = [{
  agent: 'claude', version: '2.1.0', signed_in: true, default_model: 'opus',
  models: [
    { value: 'opus', label: 'Opus', efforts: EFFORTS },
    { value: 'sonnet', label: 'Sonnet', efforts: EFFORTS },
    { value: 'haiku', label: 'Haiku', efforts: [] },
  ],
  modes: ['ask', 'auto_edit', 'plan', 'auto', 'allowed_only', 'full'],
  capabilities: { gates_commands: true },
}, {
  agent: 'codex', version: '0.151.0', signed_in: true, default_model: 'gpt-5.5-codex',
  models: [{ value: 'gpt-5.5-codex', label: 'GPT-5.5 Codex', efforts: ['low', 'medium', 'high'] }],
  modes: ['ask', 'auto_edit', 'allowed_only', 'full'],
  capabilities: { gates_commands: true },
}]
const machines = [
  { id: 3, name: 'old', online: false, accounts: null, agents: null, recent_folders: [], non_ended_sessions: 0 },
  { id: 4, name: 'studio', online: true, accounts, agents, recent_folders: ['/work/a', '/work/b'], non_ended_sessions: 3 },
  // Its active Claude account is #2.
  {
    id: 5, name: 'mini', online: true, agents, recent_folders: ['/work/m'], non_ended_sessions: 0,
    accounts: accounts.map((a) => (a.agent === 'claude' ? { ...a, active: a.id === 2 } : a)),
  },
]
const UPCOMING = [
  '2026-11-23T14:00:00Z', '2026-11-24T14:00:00Z', '2026-11-25T14:00:00Z',
  '2026-11-26T14:00:00Z', '2026-11-27T14:00:00Z',
]
const SOURCE = {
  id: 406, machine_id: 4, machine_name: 'studio', online: true, account: 1, origin: 'platform',
  title: 'Try the relay rewrite', cwd: '/work/a/.claude/worktrees/cs-406/web', agent: 'claude', model: 'sonnet', effort: 'low',
  permission_mode: 'plan', state: 'ended', display_state: 'ended', needs_input_kind: null, markers: [],
  generation: 1, meta: {}, created_at: '2026-11-01T00:00:00Z', last_activity_at: null, ended_at: null,
  end_reason: null, tmux_name: 'cs-406', report: null, report_status: null, report_attachments: null,
  start_prompt: 'Rewrite the relay to keep one future per query.',
  worktree: { path: '/work/a/.claude/worktrees/cs-406', branch: 'wm/cs-406', repo: '/work/a' },
}
// A fork of SOURCE: its folder is inside SOURCE's worktree, and it has no worktree of its own.
const FORK = {
  ...SOURCE, id: 407, title: 'Try the relay rewrite (fork)', tmux_name: 'cs-407', worktree: null,
  in_worktree: { path: '/work/a/.claude/worktrees/cs-406', repo: '/work/a' },
}

function reply(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status })
}

type Answer = (body: Record<string, unknown>) => Response

function stub({ preview, save }: { preview?: Answer; save?: Answer } = {}) {
  const fetchMock = vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
    const body = init?.body ? JSON.parse(String(init.body)) : {}
    if (url === '/_api/machines') return reply({ machines })
    if (url === '/_api/sessions/406') return reply({ session: SOURCE, events: [], answer: { buttons: [], reason: null } })
    if (url === '/_api/sessions/407') return reply({ session: FORK, events: [], answer: { buttons: [], reason: null } })
    if (url === '/_api/schedules/preview') {
      return preview ? preview(body) : reply({ describe: 'Every day at 09:00', upcoming: UPCOMING })
    }
    if (url === '/_api/schedules' && init?.method === 'POST') {
      return save ? save(body) : reply({ schedule: { ...body, id: 7 } }, 201)
    }
    if (/^\/_api\/schedules\/\d+$/.test(url) && init?.method === 'PATCH') {
      return save ? save(body) : reply({ schedule: { ...SCHEDULE, ...body } })
    }
    return reply({ detail: 'no stub' }, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

const bodies = (m: ReturnType<typeof vi.fn>, url: string, method = 'POST') => m.mock.calls
  .filter(([u, i]) => u === url && i?.method === method)
  .map(([, i]) => JSON.parse(String(i.body)))

const lastPreview = (m: ReturnType<typeof vi.fn>) => bodies(m, '/_api/schedules/preview').at(-1)

function renderAt(url: string, schedule?: Schedule, onSaved = vi.fn(), upcoming?: string[]) {
  render(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/schedules/new" element={<ScheduleForm />} />
        <Route path="/schedules/:id" element={schedule
          ? <ScheduleForm schedule={schedule} upcoming={upcoming} onSaved={onSaved} />
          : <p>schedule page</p>} />
      </Routes>
    </MemoryRouter>,
  )
  return onSaved
}

async function pick(label: string, option: string | RegExp) {
  fireEvent.keyDown(screen.getByLabelText(label), { key: 'ArrowDown' })
  const listbox = await screen.findByRole('listbox')
  fireEvent.click(within(listbox).getByRole('option', { name: option }))
  await waitFor(() => expect(screen.queryByRole('listbox')).toBeNull())
}

const type = (label: string, value: string) => fireEvent.change(screen.getByLabelText(label), { target: { value } })

const SCHEDULE: Schedule = {
  id: 1, name: 'Release notes', machine_id: 4, cwd: '/work/a', prompt: 'Draft the release notes', title: 'Old title',
  agent: 'claude', model: 'opus', effort: 'high', permission_mode: 'auto', account: 2, worktree: false,
  recurrence: { kind: 'once', date: '2026-11-19', time: '09:00' }, tz: 'America/New_York',
  anchor_at: '2026-11-01T00:00:00Z', overlap: 'skip', catch_up_minutes: 720, enabled: false,
  next_run_at: null, created_by: 'panel', created_at: '2026-11-01T00:00:00Z',
  updated_at: '2026-11-01T00:00:00Z', machine_name: 'studio', describe: 'Once on Thu Nov 19 at 09:00',
  last_run: { status: 'waiting', due_at: '2026-11-19T14:00:00Z', session_id: null, reason: 'offline' },
}

beforeEach(() => {
  // Radix Select reads these; jsdom has neither. cmdk measures its list.
  Element.prototype.scrollIntoView = () => {}
  Element.prototype.hasPointerCapture = () => false
  Element.prototype.releasePointerCapture = () => {}
  globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('ScheduleForm', () => {
  it('each repeat kind builds its recurrence body', async () => {
    const fetchMock = stub()
    renderAt('/schedules/new')
    await screen.findByLabelText('Repeat')
    await waitFor(() => expect(lastPreview(fetchMock)).toEqual({
      recurrence: { kind: 'daily', time: '09:00', days: [] }, tz: 'America/New_York',
    }))

    await pick('Repeat', 'Weekdays')
    await waitFor(() => expect(lastPreview(fetchMock).recurrence).toEqual({ kind: 'daily', time: '09:00', days: [1, 2, 3, 4, 5] }))

    await pick('Repeat', 'Selected days')
    fireEvent.click(screen.getByRole('button', { name: 'Wed' }))
    fireEvent.click(screen.getByRole('button', { name: 'Fri' }))
    expect(screen.getByRole('button', { name: 'Mon' })).toHaveAttribute('aria-pressed', 'true')
    await waitFor(() => expect(lastPreview(fetchMock).recurrence).toEqual({ kind: 'daily', time: '09:00', days: [1, 3, 5] }))

    await pick('Repeat', 'Once')
    type('Date', '2026-12-01')
    type('Time', '07:30')
    await waitFor(() => expect(lastPreview(fetchMock).recurrence).toEqual({ kind: 'once', date: '2026-12-01', time: '07:30' }))

    await pick('Repeat', 'Every N minutes or hours')
    await waitFor(() => expect(lastPreview(fetchMock).recurrence).toEqual({ kind: 'interval', every_minutes: 120 }))
    await pick('Unit', 'minutes')
    type('Every', '45')
    await waitFor(() => expect(lastPreview(fetchMock).recurrence).toEqual({ kind: 'interval', every_minutes: 45 }))

    await pick('Repeat', 'Monthly')
    await pick('Day of month', 'Last day')
    await waitFor(() => expect(lastPreview(fetchMock).recurrence).toEqual({ kind: 'monthly', day: -1, time: '07:30' }))
  })

  it('the preview is fetched as I type and shows five times', async () => {
    const fetchMock = stub({
      // jsdom, as a browser does, empties a time box that holds no valid time.
      preview: (b) => ((b.recurrence as { time?: string }).time === ''
        ? reply({ detail: 'recurrence.time must be HH:MM' }, 400)
        : reply({ describe: 'Every day at 10:15', upcoming: UPCOMING })),
    })
    renderAt('/schedules/new')
    await screen.findByLabelText('Time')
    type('Time', '10:15')
    await waitFor(() => expect(lastPreview(fetchMock).recurrence.time).toBe('10:15'))
    expect(await screen.findByText('Every day at 10:15')).toBeInTheDocument()
    // On the schedule's own clock, the zone named.
    expect(screen.getByText(
      'Next (New York time): Mon Nov 23 09:00, Tue Nov 24 09:00, Wed Nov 25 09:00, Thu Nov 26 09:00, Fri Nov 27 09:00',
    )).toBeInTheDocument()

    type('Time', '')
    expect(await screen.findByText('recurrence.time must be HH:MM')).toBeInTheDocument()
    expect(screen.queryByText(/^Next \(/)).toBeNull()
  })

  it('full access shows the warning', async () => {
    stub()
    renderAt('/schedules/new')
    await screen.findByLabelText('Permission mode')
    expect(screen.queryByText('Runs unattended with every permission granted')).toBeNull()
    await pick('Permission mode', 'Full access')
    expect(screen.getByText('Runs unattended with every permission granted')).toBeInTheDocument()
  })

  it('from=<id> prefills from the session', async () => {
    const fetchMock = stub()
    renderAt('/schedules/new?from=406')
    expect(await screen.findByLabelText('Name')).toHaveValue('Try the relay rewrite')
    expect(screen.getByLabelText('Prompt')).toHaveValue('Rewrite the relay to keep one future per query.')
    expect(screen.getByLabelText('Machine')).toHaveTextContent('studio')
    // A worktree session repeats in a new worktree of its repo, in the same subfolder.
    expect(screen.getByText('/work/a/web')).toBeInTheDocument()
    expect(screen.getByRole('switch', { name: 'New worktree' })).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByLabelText('Model')).toHaveTextContent('Sonnet')
    expect(screen.getByLabelText('Effort')).toHaveTextContent('low')
    expect(screen.getByLabelText('Permission mode')).toHaveTextContent('Plan')

    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(bodies(fetchMock, '/_api/schedules')).toHaveLength(1))
    expect(bodies(fetchMock, '/_api/schedules')[0]).toMatchObject({
      name: 'Try the relay rewrite', machine_id: 4, cwd: '/work/a/web', worktree: true,
      agent: 'claude', model: 'sonnet', effort: 'low', permission_mode: 'plan',
    })
  })

  it('Save posts and opens the schedule', async () => {
    const fetchMock = stub()
    renderAt('/schedules/new')
    await screen.findByLabelText('Name')
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    type('Name', 'Morning triage')
    type('Prompt', 'Triage the inbox')
    fireEvent.click(screen.getByRole('button', { name: '/work/a' }))
    await pick('Account', 'Pin to #2 - work')
    expect(screen.getByText(/does not follow a switch of the Mac's account/)).toBeInTheDocument()
    await pick('Overlap', 'Wait for it')
    await pick('Run when the Mac is back within', 'Skip missed runs')
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(bodies(fetchMock, '/_api/schedules')).toHaveLength(1))
    expect(bodies(fetchMock, '/_api/schedules')[0]).toEqual({
      name: 'Morning triage', machine_id: 4, cwd: '/work/a', prompt: 'Triage the inbox',
      agent: 'claude', model: 'opus', effort: 'high', permission_mode: 'auto', account: 2, worktree: false,
      recurrence: { kind: 'daily', time: '09:00', days: [] }, tz: 'America/New_York',
      overlap: 'wait', catch_up_minutes: 0,
    })
    expect(await screen.findByText('schedule page')).toBeInTheDocument()
  })

  it('a schedule of a one-account agent has no Account row', async () => {
    const one = accounts.filter((a) => !(a.agent === 'codex' && a.id === 2))
    const fetchMock = stub()
    const base = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => url === '/_api/machines'
      ? reply({ machines: machines.map((m) => (m.id === 4 ? { ...m, accounts: one } : m)) })
      : base(url, init))
    renderAt('/schedules/new')
    await screen.findByLabelText('Name')
    fireEvent.click(screen.getByRole('button', { name: '/work/a' }))
    expect(screen.getByLabelText('Account')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('radio', { name: 'Codex' }))
    expect(screen.queryByLabelText('Account')).toBeNull()
  })

  it("a Codex schedule takes Codex's models, modes and accounts", async () => {
    const fetchMock = stub()
    renderAt('/schedules/new')
    await screen.findByLabelText('Name')
    type('Name', 'Nightly review')
    type('Prompt', 'Review the open pull requests')
    fireEvent.click(screen.getByRole('button', { name: '/work/a' }))
    fireEvent.click(screen.getByRole('radio', { name: 'Codex' }))
    expect(screen.getByLabelText('Model')).toHaveTextContent('GPT-5.5 Codex')
    expect(screen.getByLabelText('Permission mode')).toHaveTextContent('Ask')
    await pick('Permission mode', 'Allowed only')
    await pick('Account', 'Pin to #1 - me@example.com')
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(bodies(fetchMock, '/_api/schedules')).toHaveLength(1))
    expect(bodies(fetchMock, '/_api/schedules')[0]).toMatchObject({
      agent: 'codex', model: 'gpt-5.5-codex', effort: 'high', permission_mode: 'allowed_only', account: 1,
    })
  })

  it('edit: a new agent is sent with its model and mode', async () => {
    const fetchMock = stub()
    renderAt('/schedules/1', { ...SCHEDULE, account: null })
    await screen.findByLabelText('Name')
    fireEvent.click(screen.getByRole('radio', { name: 'Codex' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(bodies(fetchMock, '/_api/schedules/1', 'PATCH')).toHaveLength(1))
    expect(bodies(fetchMock, '/_api/schedules/1', 'PATCH')[0]).toEqual({
      agent: 'codex', model: 'gpt-5.5-codex', permission_mode: 'ask',
    })
  })

  it('a Claude pin and Plan mode do not follow a trip through Codex back to Claude', async () => {
    const fetchMock = stub()
    renderAt('/schedules/new')
    await screen.findByLabelText('Name')
    type('Name', 'Nightly review')
    type('Prompt', 'Review the open pull requests')
    fireEvent.click(screen.getByRole('button', { name: '/work/a' }))
    await pick('Account', 'Pin to #2 - work')
    await pick('Permission mode', 'Plan')
    fireEvent.click(screen.getByRole('radio', { name: 'Codex' }))
    expect(screen.getByLabelText('Permission mode')).toHaveTextContent('Ask')
    fireEvent.click(screen.getByRole('radio', { name: 'Claude' }))
    expect(screen.getByLabelText('Account')).toHaveTextContent("The Mac's active account (#1)")
    expect(screen.getByLabelText('Permission mode')).toHaveTextContent('Auto')
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(bodies(fetchMock, '/_api/schedules')).toHaveLength(1))
    const body = bodies(fetchMock, '/_api/schedules')[0]
    expect(body).toMatchObject({ agent: 'claude', permission_mode: 'auto' })
    expect(body.account ?? null).toBeNull()
  })

  it('edit: a schedule on a Mac that has not reported its agents keeps its agent and model, and saves a rename', async () => {
    const fetchMock = stub()
    renderAt('/schedules/1', { ...SCHEDULE, machine_id: 3, machine_name: 'old', account: null })
    await screen.findByLabelText('Name')
    expect(screen.queryByRole('radio')).toBeNull()
    expect(screen.getByLabelText('Prompt')).toHaveAttribute('placeholder', 'What should Claude do each time?')
    type('Name', 'Renamed')
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(bodies(fetchMock, '/_api/schedules/1', 'PATCH')).toHaveLength(1))
    expect(bodies(fetchMock, '/_api/schedules/1', 'PATCH')[0]).toEqual({ name: 'Renamed' })
  })

  it("the prompt placeholder names the schedule's agent", async () => {
    stub()
    renderAt('/schedules/new')
    await screen.findByLabelText('Name')
    fireEvent.click(screen.getByRole('radio', { name: 'Codex' }))
    expect(screen.getByLabelText('Prompt')).toHaveAttribute('placeholder', 'What should Codex do each time?')
  })

  it("a refused save says core's words and stays", async () => {
    stub({ save: () => reply({ detail: 'prompt must not start with -' }, 400) })
    renderAt('/schedules/new')
    await screen.findByLabelText('Name')
    type('Name', 'x')
    type('Prompt', '-p')
    fireEvent.click(screen.getByRole('button', { name: '/work/a' }))
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    expect(await screen.findByText('prompt must not start with -')).toBeInTheDocument()
    expect(screen.queryByText('schedule page')).toBeNull()
  })

  it('edit Save sends only the changed fields, clearing with null', async () => {
    const fetchMock = stub()
    const onSaved = renderAt('/schedules/1', SCHEDULE)
    expect(await screen.findByLabelText('Name')).toHaveValue('Release notes')
    expect(screen.getByLabelText('Title')).toHaveValue('Old title')
    expect(screen.getByLabelText('Repeat')).toHaveTextContent('Once')
    expect(screen.getByLabelText('Date')).toHaveValue('2026-11-19')
    // Nothing changed yet: nothing to save.
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()

    type('Name', 'Release notes v2')
    type('Title', '')
    await pick('Account', /^The Mac's active account/)
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(bodies(fetchMock, '/_api/schedules/1', 'PATCH')).toHaveLength(1))
    // A done once is stored disabled: a whole-form save would read as a pause
    // and cancel its waiting run, so `enabled` is never sent from here.
    expect(bodies(fetchMock, '/_api/schedules/1', 'PATCH')[0]).toEqual({
      name: 'Release notes v2', title: null, account: null,
    })
    await waitFor(() => expect(onSaved).toHaveBeenCalled())
  })

  it('edit: a stored pin stays put, and a name edit sends only the name', async () => {
    const fetchMock = stub()
    renderAt('/schedules/1', { ...SCHEDULE, machine_id: 5, machine_name: 'mini', cwd: '/work/m', account: 2 })
    await screen.findByLabelText('Name')
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    type('Name', 'Renamed')
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(bodies(fetchMock, '/_api/schedules/1', 'PATCH')).toHaveLength(1))
    expect(bodies(fetchMock, '/_api/schedules/1', 'PATCH')[0]).toEqual({ name: 'Renamed' })
  })

  it('edit: a stored model the Mac no longer lists is shown as it is, and a name edit sends only the name', async () => {
    const fetchMock = stub()
    renderAt('/schedules/1', { ...SCHEDULE, model: 'retired', effort: 'xhigh' })
    await screen.findByLabelText('Name')
    expect(screen.getByLabelText('Model')).toHaveTextContent('retired')
    expect(screen.queryByLabelText('Effort')).toBeNull()
    type('Name', 'Renamed')
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(bodies(fetchMock, '/_api/schedules/1', 'PATCH')).toHaveLength(1))
    expect(bodies(fetchMock, '/_api/schedules/1', 'PATCH')[0]).toEqual({ name: 'Renamed' })
    // The stored model is still offered, first, beside the Mac's own.
    fireEvent.keyDown(screen.getByLabelText('Model'), { key: 'ArrowDown' })
    const options = within(await screen.findByRole('listbox')).getAllByRole('option').map((o) => o.textContent)
    expect(options).toEqual(['retired', 'Opus', 'Sonnet', 'Haiku'])
  })

  it('edit: a stored effort the model no longer lists is shown as it is, and not swapped on a name edit', async () => {
    const fetchMock = stub()
    renderAt('/schedules/1', { ...SCHEDULE, effort: 'ultra' })
    await screen.findByLabelText('Name')
    expect(screen.getByLabelText('Effort')).toHaveTextContent('ultra')
    type('Name', 'Renamed')
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(bodies(fetchMock, '/_api/schedules/1', 'PATCH')).toHaveLength(1))
    expect(bodies(fetchMock, '/_api/schedules/1', 'PATCH')[0]).toEqual({ name: 'Renamed' })
  })

  it("edit: the Mac's active account clears a stored pin even while the Mac is on that account", async () => {
    const fetchMock = stub()
    renderAt('/schedules/1', { ...SCHEDULE, machine_id: 5, machine_name: 'mini', cwd: '/work/m', account: 2 })
    await screen.findByLabelText('Name')
    expect(screen.getByLabelText('Account')).toHaveTextContent('Pin to #2 - work')
    await pick('Account', /^The Mac's active account/)
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(bodies(fetchMock, '/_api/schedules/1', 'PATCH')).toHaveLength(1))
    expect(bodies(fetchMock, '/_api/schedules/1', 'PATCH')[0]).toEqual({ account: null })
  })

  it('edit: a pin to an account the Mac no longer has shows the choice, so the owner can clear it', async () => {
    const one = accounts.filter((a) => !(a.agent === 'claude' && a.id === 2))
    const fetchMock = stub()
    const base = fetchMock.getMockImplementation()!
    fetchMock.mockImplementation(async (url: string, init?: RequestInit) => url === '/_api/machines'
      ? reply({ machines: machines.map((m) => (m.id === 4 ? { ...m, accounts: one } : m)) })
      : base(url, init))
    renderAt('/schedules/1', { ...SCHEDULE, account: 2 })
    await screen.findByLabelText('Name')
    expect(screen.getByLabelText('Account')).toHaveTextContent('#2 (no longer on this Mac)')
    await pick('Account', /^The Mac's active account/)
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(bodies(fetchMock, '/_api/schedules/1', 'PATCH')).toHaveLength(1))
    expect(bodies(fetchMock, '/_api/schedules/1', 'PATCH')[0]).toEqual({ account: null })
  })

  it("a new schedule runs on the Mac's active account unless pinned, the active one included", async () => {
    const fetchMock = stub()
    renderAt('/schedules/new')
    await screen.findByLabelText('Name')
    type('Name', 'x')
    type('Prompt', 'y')
    fireEvent.click(screen.getByRole('button', { name: '/work/a' }))
    expect(screen.getByLabelText('Account')).toHaveTextContent("The Mac's active account (#1)")
    await pick('Account', 'Pin to #1 - a@x')
    expect(screen.getByText("A pinned session stays on #1 and does not follow a switch of the Mac's account."))
      .toBeInTheDocument()
    expect(screen.queryByText(/Switching studio/)).toBeNull()
    await pick('Account', /^The Mac's active account/)
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(bodies(fetchMock, '/_api/schedules')).toHaveLength(1))
    expect(bodies(fetchMock, '/_api/schedules')[0]).not.toHaveProperty('account')
  })

  it("offers the Mac's models, and a model without efforts hides the effort choice", async () => {
    const fetchMock = stub()
    renderAt('/schedules/new')
    await screen.findByLabelText('Name')
    type('Name', 'x')
    type('Prompt', 'y')
    fireEvent.click(screen.getByRole('button', { name: '/work/a' }))
    expect(screen.getByLabelText('Model')).toHaveTextContent('Opus')
    await pick('Model', 'Haiku')
    await waitFor(() => expect(screen.queryByLabelText('Effort')).toBeNull())
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(bodies(fetchMock, '/_api/schedules')).toHaveLength(1))
    expect(bodies(fetchMock, '/_api/schedules')[0].model).toBe('haiku')
  })

  it("edit: times are on the schedule's own clock, from its stored upcoming while the rule is unchanged", async () => {
    // 08:00Z is 09:00 in Berlin, whatever this browser's zone is.
    const stored = ['2026-11-23T08:00:00Z', '2026-11-24T08:00:00Z']
    const fetchMock = stub({
      preview: () => reply({ describe: 'Every day at 09:00 (Berlin)', upcoming: ['2026-11-21T21:48:00Z'] }),
    })
    renderAt('/schedules/1', {
      ...SCHEDULE, tz: 'Europe/Berlin', recurrence: { kind: 'daily', time: '09:00', days: [] },
      describe: 'Every day at 09:00 (Berlin)', enabled: true,
    }, vi.fn(), stored)
    expect(await screen.findByText('Next (Berlin time): Mon Nov 23 09:00, Tue Nov 24 09:00')).toBeInTheDocument()
    // A changed rule shows the live preview instead.
    type('Time', '10:00')
    await waitFor(() => expect(lastPreview(fetchMock).recurrence.time).toBe('10:00'))
    expect(await screen.findByText('Next (Berlin time): Sat Nov 21 22:48')).toBeInTheDocument()
  })

  it('Selected days with no day picked cannot be saved', async () => {
    stub()
    renderAt('/schedules/new')
    await screen.findByLabelText('Name')
    type('Name', 'x')
    type('Prompt', 'y')
    fireEvent.click(screen.getByRole('button', { name: '/work/a' }))
    await pick('Repeat', 'Selected days')
    expect(screen.getByRole('button', { name: 'Save' })).toBeEnabled()
    fireEvent.click(screen.getByRole('button', { name: 'Mon' }))
    expect(screen.getByText('Pick at least one day')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
  })

  it("from=<id> of a fork in another session's worktree repeats in a new worktree of that repo, as core's _from_session does", async () => {
    const fetchMock = stub()
    renderAt('/schedules/new?from=407')
    expect(await screen.findByLabelText('Name')).toHaveValue('Try the relay rewrite (fork)')
    expect(screen.getByText('/work/a/web')).toBeInTheDocument()
    expect(screen.getByRole('switch', { name: 'New worktree' })).toHaveAttribute('aria-checked', 'true')

    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(bodies(fetchMock, '/_api/schedules')).toHaveLength(1))
    expect(bodies(fetchMock, '/_api/schedules')[0]).toMatchObject({ cwd: '/work/a/web', worktree: true })
  })

  it("from=<id> folds the subfolder only inside the worktree's own path, as core's _from_session does", async () => {
    // cs-4060 is not inside cs-406: core reads its folder as the repo itself.
    SOURCE.cwd = '/work/a/.claude/worktrees/cs-4060/web'
    try {
      stub()
      renderAt('/schedules/new?from=406')
      await screen.findByLabelText('Name')
      const folder = screen.getByRole('button', { name: '/work/a' })
      expect(folder).toHaveAttribute('aria-pressed', 'true')
    } finally {
      SOURCE.cwd = '/work/a/.claude/worktrees/cs-406/web'
    }
  })

  describe('the date a once starts with', () => {
    afterEach(() => vi.useRealTimers())

    async function onceDateAt(now: string, schedule?: Schedule) {
      vi.useFakeTimers({ toFake: ['Date'] })
      vi.setSystemTime(new Date(now))
      stub()
      renderAt(schedule ? '/schedules/1' : '/schedules/new', schedule)
      await screen.findByLabelText('Repeat')
      await pick('Repeat', 'Once')
      return (screen.getByLabelText('Date') as HTMLInputElement).value
    }

    it("is today while 09:00 in the schedule's zone is still ahead", async () => {
      // 00:30 in New York on Nov 22; the browser's zone does not matter.
      expect(await onceDateAt('2026-11-22T05:30:00Z')).toBe('2026-11-22')
    })

    it('is tomorrow once 09:00 has passed there', async () => {
      expect(await onceDateAt('2026-11-22T15:00:00Z')).toBe('2026-11-23')
    })

    it('stays on New York dates around its midnight', async () => {
      // 23:30 Nov 22 in New York (04:30Z Nov 23): tomorrow is Nov 23, not Nov 24.
      expect(await onceDateAt('2026-11-23T04:30:00Z')).toBe('2026-11-23')
      cleanup()
      // 00:05 Nov 23 in New York (05:05Z): still before 09:00, so today.
      expect(await onceDateAt('2026-11-23T05:05:00Z')).toBe('2026-11-23')
    })

    it("moves to the new zone's next 09:00 when the zone changes, unless the owner set it", async () => {
      // cmdk measures its list with these, and jsdom has neither.
      globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver
      Element.prototype.scrollIntoView ??= () => {}
      const zone = async (name: string) => {
        fireEvent.click(screen.getByRole('combobox', { name: 'Time zone' }))
        fireEvent.click(await screen.findByRole('option', { name: name }))
      }
      // 05:00 Nov 22 in New York, 19:00 Nov 22 in Tokyo.
      expect(await onceDateAt('2026-11-22T10:00:00Z')).toBe('2026-11-22')
      await zone('Asia/Tokyo')
      expect((screen.getByLabelText('Date') as HTMLInputElement).value).toBe('2026-11-23')
      fireEvent.change(screen.getByLabelText('Date'), { target: { value: '2026-11-30' } })
      await zone('America/New_York')
      expect((screen.getByLabelText('Date') as HTMLInputElement).value).toBe('2026-11-30')
    })

    it("reads the schedule's own zone, not New York's", async () => {
      const tokyo: Schedule = { ...SCHEDULE, recurrence: { kind: 'daily', time: '09:00', days: [] }, tz: 'Asia/Tokyo' }
      // 19:00 Nov 22 in Tokyo (past 09:00) but 05:00 in New York.
      expect(await onceDateAt('2026-11-22T10:00:00Z', tokyo)).toBe('2026-11-23')
      cleanup()
      // 05:00 Nov 23 in Tokyo (before 09:00) but 15:00 Nov 22 in New York.
      expect(await onceDateAt('2026-11-22T20:00:00Z', tokyo)).toBe('2026-11-23')
    })
  })

  it('from=<id> cuts a long title to the 80 characters core accepts', async () => {
    const long = 'x'.repeat(95)
    SOURCE.title = long
    try {
      stub()
      renderAt('/schedules/new?from=406')
      await screen.findByLabelText('Name')
      await waitFor(() => expect(screen.getByLabelText('Name')).toHaveValue('x'.repeat(80)))
    } finally {
      SOURCE.title = 'Try the relay rewrite'
    }
  })

  it('from=<id> cuts by characters, so an emoji at the cut stays whole', async () => {
    // Core counts code points; a cut by UTF-16 units would leave half of the emoji.
    SOURCE.title = 'x'.repeat(79) + '😀' + 'tail'
    try {
      stub()
      renderAt('/schedules/new?from=406')
      await screen.findByLabelText('Name')
      await waitFor(() => expect(screen.getByLabelText('Name')).toHaveValue('x'.repeat(79) + '😀'))
    } finally {
      SOURCE.title = 'Try the relay rewrite'
    }
  })

  it('edit: a new time is sent as the whole rule', async () => {
    const fetchMock = stub()
    renderAt('/schedules/1', SCHEDULE)
    await screen.findByLabelText('Time')
    type('Time', '10:00')
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(bodies(fetchMock, '/_api/schedules/1', 'PATCH')).toHaveLength(1))
    expect(bodies(fetchMock, '/_api/schedules/1', 'PATCH')[0]).toEqual({
      recurrence: { kind: 'once', date: '2026-11-19', time: '10:00' },
    })
  })
})
