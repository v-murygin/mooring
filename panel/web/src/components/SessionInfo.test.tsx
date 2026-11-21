import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import type { Machine } from '@/api/machines'
import type { SessionDetail } from '@/api/sessions'
import { SessionInfo } from './SessionInfo'
import { useCommandFollow } from './useCommandFollow'

function detail(over: Partial<SessionDetail['session']> = {}, events: SessionDetail['events'] = []): SessionDetail {
  return {
    session: {
      id: 42, machine_id: 2, machine_name: 'studio', online: true, account: 1, origin: 'platform',
      title: 'Fix it', cwd: '/Users/me/app', model: 'opus', effort: 'high', permission_mode: 'auto',
      state: 'running', display_state: 'running', needs_input_kind: null, markers: [],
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

function reply(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status })
}

const noop = () => {}

/** The Session frame holds Stop's follow-up; this stands in for it. */
function Framed({ d, placement, machine }: {
  d: SessionDetail
  placement: 'column' | 'sheet'
  machine: Machine | null
}) {
  const stop = useCommandFollow(d.session.machine_name, noop)
  return (
    <SessionInfo
      detail={d}
      machine={machine}
      onChanged={noop}
      stop={stop}
      placement={placement}
      open
      onOpenChange={noop}
    />
  )
}

function renderInfo(d: SessionDetail, {
  placement = 'column' as 'column' | 'sheet', machine = null as Machine | null,
} = {}) {
  render(
    <MemoryRouter>
      <Framed d={d} placement={placement} machine={machine} />
    </MemoryRouter>,
  )
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('SessionInfo', () => {
  it('an expired stop says the machine is unreachable', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async (url: string) =>
      url.includes('/commands/')
        ? reply({ command: { id: 'c1', type: 'stop', status: 'expired', detail: null } })
        : reply({ command_id: 'c1' }, 201)))
    renderInfo(detail())
    fireEvent.click(screen.getByRole('button', { name: 'Stop session' }))
    expect(screen.getByRole('dialog', { name: 'Stop Fix it?' })).toHaveTextContent(
      'Ends the Claude Code session in cs-42 on studio. Resume starts it again.')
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
    expect(within(facts).getByText('#1')).toBeInTheDocument()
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
})
