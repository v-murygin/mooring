import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { useState } from 'react'
import { MemoryRouter } from 'react-router-dom'

import type { Machine } from '@/api/machines'
import type { SessionDetail } from '@/api/sessions'
import { SessionInfo } from './SessionInfo'
import { publishSessionTabs } from './SessionTabs'
import { useCommandFollow } from './useCommandFollow'

function detail(over: Partial<SessionDetail['session']> = {}, events: SessionDetail['events'] = []): SessionDetail {
  return {
    session: {
      id: 42, machine_id: 2, machine_name: 'studio', online: true, account: 1, origin: 'platform',
      title: 'Fix it', cwd: '/Users/me/app', model: 'opus', effort: 'high', permission_mode: 'auto',
      state: 'running', display_state: 'running', needs_input_kind: null, markers: [], agent: 'claude',
      generation: 3, meta: {}, created_at: '2026-11-20T10:00:00Z', last_activity_at: null,
      ended_at: null, end_reason: null, tmux_name: 'cs-42', report: null, report_status: null,
      report_attachments: null, ...over,
    },
    events,
    answer: { buttons: [], reason: null },
  }
}

const MACHINE: Machine = {
  id: 2, name: 'studio', online: true, last_seen_at: null, agent_version: null,
  cswap_version: null, roots: null, recent_folders: null, has_watchdog: false,
  non_ended_sessions: 1, agents: null,
  accounts: [
    { agent: 'claude', id: 1, label: 'a@x', active: true, signed_in: true, usage: null },
    { agent: 'claude', id: 2, label: 'b@x', active: false, signed_in: true, usage: null },
    { agent: 'codex', id: 1, label: 'me@example.com', active: true, signed_in: true, usage: null },
  ],
}

function reply(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status })
}

const noop = () => {}

/** The Session frame holds Stop's follow-up, the detail and its refresh;
 *  this stands in for it. `refreshed` is the detail the refresh brings. */
function Framed({ d, placement, machine, refreshed, onOpenChange }: {
  d: SessionDetail
  placement: 'column' | 'sheet'
  machine: Machine | null
  refreshed?: SessionDetail
  onOpenChange?: (open: boolean) => void
}) {
  const [after, setAfter] = useState<SessionDetail | null>(null)
  const stop = useCommandFollow(d.session.machine_name, noop)
  return (
    <SessionInfo
      detail={after ?? d}
      machine={machine}
      onChanged={async () => { if (refreshed) setAfter(refreshed) }}
      stop={stop}
      placement={placement}
      open
      onOpenChange={onOpenChange ?? noop}
    />
  )
}

function renderInfo(d: SessionDetail, {
  placement = 'column' as 'column' | 'sheet', machine = null as Machine | null,
  refreshed = undefined as SessionDetail | undefined, onOpenChange = noop as (open: boolean) => void,
} = {}) {
  render(
    <MemoryRouter>
      <Framed d={d} placement={placement} machine={machine} refreshed={refreshed} onOpenChange={onOpenChange} />
    </MemoryRouter>,
  )
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  publishSessionTabs(null)
})

const AT_040: Machine = { ...MACHINE, agent_version: '0.4.0' }
const WORKTREE = {
  path: '/Users/me/app/.claude/worktrees/cs-42', branch: 'wm/cs-42', repo: '/Users/me/app', base: '23e5692',
}
const ENDED = { state: 'ended' as const, display_state: 'ended', ended_at: '2026-11-20T12:00:00Z', end_reason: 'exited' }
const postsTo = (m: ReturnType<typeof vi.fn>, part: string) =>
  m.mock.calls.filter(([u, i]) => i?.method === 'POST' && String(u).includes(part))

describe('SessionInfo', () => {
  it('an expired stop says the machine is unreachable', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async (url: string) =>
      url.includes('/commands/')
        ? reply({ command: { id: 'c1', type: 'stop', status: 'expired', detail: null } })
        : reply({ command_id: 'c1' }, 201)))
    renderInfo(detail())
    fireEvent.click(screen.getByRole('button', { name: 'Stop session' }))
    expect(screen.getByRole('dialog', { name: 'Stop Fix it?' })).toHaveTextContent(
      'Ends the Claude session in cs-42 on studio. Resume starts it again.')
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }))
    expect(await screen.findByText('studio is unreachable - not done')).toBeInTheDocument()
    expect(screen.queryByText('Stopping...')).toBeNull()
  })

  it('shows the fields with permission mode and generation', () => {
    renderInfo(detail({ meta: { label: 'Panel work' }, online: false }))
    const facts = screen.getByRole('region', { name: 'Session' })
    expect(within(facts).getByText('Panel work')).toBeInTheDocument()
    expect(within(facts).getByText('auto')).toBeInTheDocument()
    expect(within(facts).getByText('3')).toBeInTheDocument()
    expect(within(facts).getByText('opus / high')).toBeInTheDocument()
    // Pinned, on a Mac not read yet: the number alone.
    expect(within(facts).getByText('#1, pinned')).toBeInTheDocument()
    expect(within(facts).getByText('/Users/me/app')).toBeInTheDocument()
    expect(within(facts).getByText('offline')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Dates' })).toHaveTextContent('Started')
  })

  it('copies the folder path and the session id', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    renderInfo(detail())
    fireEvent.click(screen.getByRole('button', { name: 'Copy folder path' }))
    fireEvent.click(screen.getByRole('button', { name: 'Copy session id' }))
    await vi.waitFor(() => expect(writeText.mock.calls).toEqual([['/Users/me/app'], ['cs-42']]))
  })

  it('has no Stop and no Resume for an ended external session, and names the ending', () => {
    renderInfo(detail({ origin: 'external', state: 'ended', display_state: 'ended', end_reason: 'exited' }))
    expect(screen.queryByRole('button', { name: 'Stop session' })).toBeNull()
    expect(screen.queryByRole('button', { name: /Resume/ })).toBeNull()
    expect(screen.getByRole('region', { name: 'Dates' })).toHaveTextContent('exited')
  })

  it('links to the machine', () => {
    renderInfo(detail())
    expect(screen.getByRole('link', { name: 'Open studio' })).toHaveAttribute('href', '/machines?machine=2')
  })

  it('is a sheet titled Session info below 1280 and the Session details column from 1280', () => {
    renderInfo(detail(), { placement: 'sheet' })
    expect(screen.getByRole('dialog', { name: 'Session info' })).toBeInTheDocument()
    expect(screen.queryByRole('complementary', { name: 'Session details' })).toBeNull()
    cleanup()
    renderInfo(detail())
    expect(screen.getByRole('complementary', { name: 'Session details' })).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('switches the account from the session, with the other-sessions warning', () => {
    renderInfo(detail(), { machine: MACHINE })
    // One group under one title, at the info's own level.
    expect(screen.getByRole('heading', { level: 3, name: 'Account' })).toBeInTheDocument()
    expect(screen.queryByRole('heading', { name: 'Accounts' })).toBeNull()
    fireEvent.click(within(screen.getByRole('region', { name: 'Account' }))
      .getByRole('button', { name: 'Switch to #2 - b@x' }))
    expect(screen.getByRole('dialog', { name: 'Switch studio to #2?' })).toHaveTextContent(
      'Switching studio to #2 also switches its 1 other running sessions')
  })

  it("says the session's account: the Mac's active one, or the one it is pinned to", () => {
    renderInfo(detail({ account: null }), { machine: MACHINE })
    expect(screen.getByText("#1 - a@x, the Mac's active account")).toBeInTheDocument()
    cleanup()
    renderInfo(detail({ account: 2 }), { machine: MACHINE })
    expect(screen.getByText('#2 - b@x, pinned')).toBeInTheDocument()
  })

  it("names the session's agent", () => {
    renderInfo(detail({ agent: 'codex' }))
    expect(within(screen.getByRole('region', { name: 'Session' })).getByText('Codex')).toBeInTheDocument()
  })

  it('warns for an agent that runs commands without asking, from its capabilities or else its entry', () => {
    renderInfo(detail({ agent: 'hermes', capabilities: { gates_commands: false } }))
    expect(screen.getByText('Hermes runs shell commands without asking, in every mode')).toBeInTheDocument()
    cleanup()
    renderInfo(detail({ capabilities: { gates_commands: true } }))
    expect(screen.queryByText(/runs shell commands without asking/)).toBeNull()
    cleanup()
    const hermes = {
      agent: 'hermes', version: '1', signed_in: true, models: [], default_model: null, modes: ['ask'],
      capabilities: { gates_commands: false },
      min_version: null, below_min: false,
    }
    renderInfo(detail({ agent: 'hermes', capabilities: null }), { machine: { ...MACHINE, agents: [hermes] } })
    expect(screen.getByText('Hermes runs shell commands without asking, in every mode')).toBeInTheDocument()
  })

  const USAGE = { fiveHour: { pct: 12 }, sevenDay: { pct: 34 } }

  it("a Codex session shows its account and limits as information, with no switch", () => {
    const codex = { agent: 'codex', id: 1, label: 'me@example.com', active: true, signed_in: true, usage: USAGE }
    renderInfo(detail({ agent: 'codex', account: null }),
      { machine: { ...MACHINE, accounts: [...MACHINE.accounts!.slice(0, 2), codex] } })
    expect(screen.getByText("#1 - me@example.com, the Mac's active account")).toBeInTheDocument()
    const group = screen.getByRole('region', { name: 'Account' })
    expect(within(group).getByText('me@example.com')).toBeInTheDocument()
    expect(within(group).queryByText('a@x')).toBeNull()
    expect(within(group).getByRole('meter', { name: '5 h usage' })).toHaveAttribute('aria-valuenow', '12')
    expect(within(group).getByRole('meter', { name: '7 d usage' })).toHaveAttribute('aria-valuenow', '34')
    expect(within(group).queryAllByRole('button')).toHaveLength(0)
  })

  it('a Hermes session shows its account and limits without a switch', () => {
    const hermes = { agent: 'hermes', id: 1, label: 'nous', active: true, signed_in: true, usage: USAGE }
    renderInfo(detail({ agent: 'hermes', account: null }),
      { machine: { ...MACHINE, accounts: [...MACHINE.accounts!, hermes] } })
    expect(screen.getByText("#1 - nous, the Mac's active account")).toBeInTheDocument()
    const group = screen.getByRole('region', { name: 'Account' })
    expect(within(group).getByRole('meter', { name: '5 h usage' })).toHaveAttribute('aria-valuenow', '12')
    expect(within(group).queryAllByRole('button')).toHaveLength(0)
  })

  it('a Claude session with one account shows its limits and has no switch', () => {
    const one = { ...MACHINE.accounts![0], usage: USAGE }
    renderInfo(detail({ account: null }), { machine: { ...MACHINE, accounts: [one] } })
    expect(screen.getByText("#1 - a@x, the Mac's active account")).toBeInTheDocument()
    const group = screen.getByRole('region', { name: 'Account' })
    expect(within(group).getByRole('meter', { name: '7 d usage' })).toHaveAttribute('aria-valuenow', '34')
    expect(within(group).queryAllByRole('button')).toHaveLength(0)
  })

  it('shows the report of a live session in full', () => {
    renderInfo(detail({ report: 'All **green**.', report_status: 'done' }))
    expect(screen.getByRole('heading', { level: 3, name: 'Report' })).toBeInTheDocument()
    expect(screen.getByText('green')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Show all' })).toBeNull()
  })

  it('folds the timeline, newest first, and says when there are no events', () => {
    renderInfo(detail({}, [
      { id: 1, type: 'core.started', at: '2026-11-20T10:00:00Z', payload: null },
      { id: 2, type: 'wm.report', at: '2026-11-20T11:00:00Z', payload: { status: 'done' } },
    ] as SessionDetail['events']))
    const fold = screen.getByRole('button', { name: 'Timeline (2)' })
    expect(fold).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(fold)
    const types = screen.getAllByText(/^(core\.started|wm\.report)$/).map((el) => el.textContent)
    expect(types).toEqual(['wm.report', 'core.started'])
    cleanup()
    renderInfo(detail())
    fireEvent.click(screen.getByRole('button', { name: 'Timeline (0)' }))
    expect(screen.getByText('No events yet.')).toBeInTheDocument()
  })

  it('Archive is offered only for an ended session, and Unarchive for an archived one', async () => {
    const fetchMock = vi.fn().mockImplementation(async () => reply({ session: {} }))
    vi.stubGlobal('fetch', fetchMock)
    renderInfo(detail())
    expect(screen.queryByRole('button', { name: 'Archive' })).toBeNull()
    expect(screen.queryByRole('button', { name: 'Unarchive' })).toBeNull()
    cleanup()

    const archivedRow = detail({ ...ENDED, archived_at: '2026-11-20T13:00:00Z' })
    renderInfo(detail(ENDED), { refreshed: archivedRow })
    fireEvent.click(screen.getByRole('button', { name: 'Archive' }))
    // Busy until the frame's refresh has answered; then the row says it.
    expect(screen.getByRole('button', { name: 'Archive' })).toBeDisabled()
    await vi.waitFor(() => expect(postsTo(fetchMock, '/sessions/42/archive')).toHaveLength(1))
    expect(await screen.findByRole('button', { name: 'Unarchive' })).toBeEnabled()
    cleanup()

    renderInfo(archivedRow, { refreshed: detail(ENDED) })
    fireEvent.click(screen.getByRole('button', { name: 'Unarchive' }))
    await vi.waitFor(() => expect(postsTo(fetchMock, '/sessions/42/unarchive')).toHaveLength(1))
    expect(await screen.findByRole('button', { name: 'Archive' })).toBeInTheDocument()
  })

  it("Duplicate opens /new with the source's settings", () => {
    renderInfo(detail(ENDED))
    expect(screen.getByRole('link', { name: 'Duplicate' })).toHaveAttribute('href', '/new?duplicate=42')
  })

  it('Fork is offered for a session with a conversation, and opens the fork dialog', () => {
    renderInfo(detail())
    expect(screen.queryByRole('button', { name: 'Fork' })).toBeNull()
    cleanup()
    renderInfo(detail({ agent_session_id: 'abc' }))
    fireEvent.click(screen.getByRole('button', { name: 'Fork' }))
    expect(screen.getByRole('dialog', { name: 'Fork cs-42' })).toBeInTheDocument()
  })

  it('Repeat on a schedule opens the schedule form from this session, when it has a first prompt', () => {
    renderInfo(detail({ start_prompt: 'fix the build' }))
    expect(screen.getByRole('link', { name: 'Repeat on a schedule' })).toHaveAttribute('href', '/schedules/new?from=42')
    cleanup()
    // No first prompt to repeat, or a session the platform did not start.
    renderInfo(detail({ start_prompt: null }))
    expect(screen.queryByRole('link', { name: 'Repeat on a schedule' })).toBeNull()
    cleanup()
    renderInfo(detail({ origin: 'external', start_prompt: 'fix the build' }))
    expect(screen.queryByRole('link', { name: 'Repeat on a schedule' })).toBeNull()
  })

  it('names the session it was forked from, as a link', () => {
    renderInfo(detail({ forked_from: 12 }))
    expect(screen.getByRole('link', { name: 'Forked from cs-12' })).toHaveAttribute('href', '/sessions/12')
  })

  it('the Changes item says the summary and opens the tab', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async (url: string) =>
      url === '/_api/sessions/42/changes'
        ? reply({ repo: '/Users/me/app', branch: 'main', head: 'x', truncated: false, files: [
          { path: 'a.ts', status: 'M', added: 3, removed: 1, binary: false },
          { path: 'b.ts', status: 'A', added: 10, removed: 0, binary: false },
        ] })
        : reply({}, 404)))
    const openTab = vi.fn()
    publishSessionTabs({ tab: 'chat', available: ['chat', 'changes'], openTab })
    renderInfo(detail(), { machine: AT_040 })
    const item = screen.getByRole('button', { name: 'Changes' })
    expect(await screen.findByText('2 files, +13 -1')).toBeInTheDocument()
    fireEvent.click(item)
    expect(openTab).toHaveBeenCalledWith('changes')
    cleanup()

    // Below 1280 Session info is a sheet over the tab: opening it closes the sheet.
    const onOpenChange = vi.fn()
    renderInfo(detail(), { machine: AT_040, placement: 'sheet', onOpenChange })
    fireEvent.click(screen.getByRole('button', { name: 'Changes' }))
    expect(openTab).toHaveBeenCalledTimes(2)
    expect(onOpenChange).toHaveBeenCalledWith(false)
    cleanup()
    // The column beside the session stays open.
    const columnOpen = vi.fn()
    renderInfo(detail(), { machine: AT_040, onOpenChange: columnOpen })
    fireEvent.click(screen.getByRole('button', { name: 'Changes' }))
    expect(columnOpen).not.toHaveBeenCalled()
    cleanup()

    // No Changes tab on screen (an agent below 0.4.0): no item.
    publishSessionTabs({ tab: 'chat', available: ['chat'], openTab })
    renderInfo(detail(), { machine: MACHINE })
    expect(screen.queryByRole('button', { name: 'Changes' })).toBeNull()
  })

  it('the Changes summary is read again when the session goes idle or ends', async () => {
    let added = 3
    const fetchMock = vi.fn().mockImplementation(async (url: string) =>
      url === '/_api/sessions/42/changes'
        ? reply({ repo: '/Users/me/app', branch: 'main', head: 'x', truncated: false, files: [
          { path: 'a.ts', status: 'M', added, removed: 1, binary: false },
        ] })
        : reply({}, 404))
    vi.stubGlobal('fetch', fetchMock)
    publishSessionTabs({ tab: 'chat', available: ['chat', 'changes'], openTab: () => {} })
    const view = render(<MemoryRouter><Framed d={detail()} placement="column" machine={AT_040} /></MemoryRouter>)
    expect(await screen.findByText('1 file, +3 -1')).toBeInTheDocument()
    added = 7
    view.rerender(<MemoryRouter><Framed d={detail({ last_activity_at: '2026-11-20T10:05:00Z' })} placement="column" machine={AT_040} /></MemoryRouter>)
    view.rerender(<MemoryRouter><Framed d={detail({ state: 'idle', display_state: 'idle' })} placement="column" machine={AT_040} /></MemoryRouter>)
    expect(await screen.findByText('1 file, +7 -1')).toBeInTheDocument()
    added = 9
    view.rerender(<MemoryRouter><Framed d={detail({ ...ENDED })} placement="column" machine={AT_040} /></MemoryRouter>)
    expect(await screen.findByText('1 file, +9 -1')).toBeInTheDocument()
    const reads = fetchMock.mock.calls.filter(([u]) => u === '/_api/sessions/42/changes').length
    expect(reads).toBe(3)
  })

  it('shows the worktree with its path to copy', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { clipboard: { writeText } })
    renderInfo(detail({ worktree: WORKTREE }))
    expect(screen.getByText('Worktree - wm/cs-42')).toBeInTheDocument()
    expect(screen.getByText(WORKTREE.path)).toBeInTheDocument()
    // Live: no removal yet.
    expect(screen.queryByRole('button', { name: 'Remove worktree' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Copy worktree path' }))
    await vi.waitFor(() => expect(writeText).toHaveBeenCalledWith(WORKTREE.path))
    cleanup()
    renderInfo(detail({ ...ENDED, worktree: { ...WORKTREE, kept_at: '2026-11-21T12:00:00Z', has_changes: true } }))
    expect(screen.getByText('has changes')).toBeInTheDocument()
  })

  it('Remove worktree confirms and follows the command', async () => {
    let status = 'done'
    let detailText: string | null = null
    const fetchMock = vi.fn().mockImplementation(async (url: string) =>
      url.includes('/commands/')
        ? reply({ command: { id: 'c1', type: 'worktree_remove', status, detail: detailText } })
        : reply({ command_id: 'c1' }, 201))
    vi.stubGlobal('fetch', fetchMock)
    renderInfo(detail({ ...ENDED, worktree: WORKTREE }))
    fireEvent.click(screen.getByRole('button', { name: 'Remove worktree' }))
    expect(screen.getByRole('dialog', { name: 'Remove the worktree of cs-42?' })).toHaveTextContent(
      'Its folder goes; the branch wm/cs-42 stays. Refused while it has uncommitted changes.')
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }))
    expect(await screen.findByText('Removed')).toBeInTheDocument()
    expect(postsTo(fetchMock, '/sessions/42/worktree/remove')).toHaveLength(1)
    // Until the poll brings `removed_at`, a second removal is not offered.
    expect(screen.getByRole('button', { name: 'Remove worktree' })).toBeDisabled()
    cleanup()

    status = 'failed'
    detailText = "fatal: '/Users/me/app/.claude/worktrees/cs-42' contains modified or untracked files"
    renderInfo(detail({ ...ENDED, worktree: WORKTREE }))
    fireEvent.click(screen.getByRole('button', { name: 'Remove worktree' }))
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }))
    expect(await screen.findByText(`Failed: ${detailText}`)).toBeInTheDocument()
    cleanup()

    status = 'expired'
    renderInfo(detail({ ...ENDED, worktree: WORKTREE }))
    fireEvent.click(screen.getByRole('button', { name: 'Remove worktree' }))
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }))
    expect(await screen.findByText('studio is unreachable - not done')).toBeInTheDocument()
    cleanup()

    // A fork working in the worktree: core refuses, and its text is said.
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () =>
      reply({ detail: 'Another session works in this worktree' }, 409)))
    renderInfo(detail({ ...ENDED, worktree: WORKTREE }))
    fireEvent.click(screen.getByRole('button', { name: 'Remove worktree' }))
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }))
    expect(await screen.findByText('Another session works in this worktree')).toBeInTheDocument()
  })

  it('a removal that deleted ignored files names them', async () => {
    // git deletes ignored files with the worktree; the agent names them, and so does the panel.
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async (url: string) =>
      url.includes('/commands/')
        ? reply({ command: { id: 'c1', type: 'worktree_remove', status: 'done',
          detail: 'removed; deleted ignored files: .env, notes/' } })
        : reply({ command_id: 'c1' }, 201)))
    renderInfo(detail({ ...ENDED, worktree: WORKTREE }))
    fireEvent.click(screen.getByRole('button', { name: 'Remove worktree' }))
    fireEvent.click(screen.getByRole('button', { name: 'Remove' }))
    expect(await screen.findByText('Removed - deleted ignored files: .env, notes/')).toBeInTheDocument()
  })

  it('a removed worktree says so and offers no removal', () => {
    renderInfo(detail({ ...ENDED, worktree: { ...WORKTREE, removed_at: '2026-11-21T09:00:00Z' } }))
    expect(screen.getByText('Worktree removed')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Remove worktree' })).toBeNull()
  })

  it('shows the pull request with its status, linking to it', () => {
    const pr = { number: 123, url: 'https://github.com/o/r/pull/123', state: 'merged' as const,
      checks: 'passing' as const, conflict: false, review: 'approved' as const }
    renderInfo(detail({ pr, pr_status: 'merged' }))
    const facts = screen.getByRole('region', { name: 'Session' })
    const link = within(facts).getByRole('link', { name: '#123 · Merged' })
    expect(link).toHaveAttribute('href', 'https://github.com/o/r/pull/123')
    expect(within(facts).getByText('Pull request')).toBeInTheDocument()
  })

  it('has no pull request row without one', () => {
    renderInfo(detail())
    expect(within(screen.getByRole('region', { name: 'Session' })).queryByText('Pull request')).toBeNull()
  })

  it('continue on the mac hidden without continue_on_mac and on external rows', () => {
    const canResume = { capabilities: { continue_on_mac: true } }
    // Offered on a live platform session whose agent reopens a conversation in a terminal.
    renderInfo(detail({ ...canResume, state: 'idle', display_state: 'idle' }))
    expect(screen.getByRole('button', { name: 'Continue on the Mac' })).toBeInTheDocument()
    cleanup()
    for (const hidden of [
      { capabilities: { continue_on_mac: false, resume: true } },
      { capabilities: null },
      {},
      { ...canResume, origin: 'external' as const },
      { ...canResume, ...ENDED },
      { ...canResume, state: 'starting' as const, display_state: 'starting' },
      { ...canResume, handoff_pending: true },
      { ...canResume, stopping: true },
    ]) {
      renderInfo(detail(hidden))
      expect(screen.queryByRole('button', { name: 'Continue on the Mac' })).toBeNull()
      cleanup()
    }
  })

  it("continue on the mac reads its agent's entry on the Mac until the session has identified", () => {
    const claude = {
      agent: 'claude', version: '2.1.0', signed_in: true, models: [], default_model: null, modes: ['ask'],
      capabilities: { continue_on_mac: true },
      min_version: null, below_min: false,
    }
    renderInfo(detail({ capabilities: null, state: 'idle', display_state: 'idle' }), { machine: { ...MACHINE, agents: [claude] } })
    expect(screen.getByRole('button', { name: 'Continue on the Mac' })).toBeInTheDocument()
    cleanup()
    // Its own capabilities win once it has them.
    renderInfo(detail({ capabilities: { continue_on_mac: false }, state: 'idle', display_state: 'idle' }),
      { machine: { ...MACHINE, agents: [claude] } })
    expect(screen.queryByRole('button', { name: 'Continue on the Mac' })).toBeNull()
  })

  it('continue on the mac asks the Mac and follows the stop', async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string) =>
      url.includes('/commands/')
        ? reply({ command: { id: 'c1', type: 'stop', status: 'done', detail: null } })
        : reply({ command_id: 'c1' }))
    vi.stubGlobal('fetch', fetchMock)
    const refreshed = detail({ ...ENDED, end_reason: 'handed_off' })
    renderInfo(detail({ capabilities: { continue_on_mac: true }, state: 'idle', display_state: 'idle' }), { refreshed })
    fireEvent.click(screen.getByRole('button', { name: 'Continue on the Mac' }))
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Continue on the Mac' }))
    await waitFor(() => expect(postsTo(fetchMock, '/sessions/42/handoff')).toHaveLength(1))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(fetchMock.mock.calls.some(([u]) => String(u) === '/_api/commands/c1')).toBe(true)
  })
})
