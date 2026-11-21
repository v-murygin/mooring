import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import type { SessionRow } from '@/api/sessions'
import type { Machine } from '@/api/machines'

const { listSessions, listMachines } = vi.hoisted(() => ({
  listSessions: vi.fn(),
  listMachines: vi.fn(),
}))
vi.mock('@/api/sessions', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/sessions')>()),
  listSessions,
}))
vi.mock('@/api/machines', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/machines')>()),
  listMachines,
}))

import { Sessions } from './Sessions'

function row(over: Partial<SessionRow>): SessionRow {
  return {
    id: 42, machine_id: 2, machine_name: 'studio', online: true, account: 1, origin: 'platform',
    title: 'Fix it', cwd: '/Users/me/Development/app', model: 'opus', effort: 'high',
    permission_mode: 'auto', state: 'running', display_state: 'running', needs_input_kind: null,
    markers: [], generation: 0, meta: {}, created_at: '2026-11-20T10:00:00Z',
    last_activity_at: '2026-11-20T10:05:00Z', ended_at: null, end_reason: null,
    tmux_name: 'cs-42', ...over,
  }
}

function machine(id: number, name: string): Machine {
  return {
    id, name, online: true, last_seen_at: null, agent_version: null, cswap_version: null,
    cswap_auto: null, roots: null, accounts: null, recent_folders: null, has_watchdog: false,
    non_ended_sessions: 0,
  }
}

beforeEach(() => {
  listSessions.mockReset().mockResolvedValue([
    row({ id: 42, meta: { label: 'Panel work' } }),
    row({ id: 43, title: null, cwd: '/Users/me/Development/site', origin: 'external',
          state: 'needs_input', display_state: 'needs_input' }),
  ])
  listMachines.mockReset().mockResolvedValue([machine(1, 'book'), machine(2, 'studio')])
})

afterEach(cleanup)

describe('Sessions', () => {
  it('Sessions filters', async () => {
    render(<MemoryRouter><Sessions /></MemoryRouter>)
    expect(await screen.findByText('Panel work')).toBeInTheDocument()
    expect(listSessions).toHaveBeenLastCalledWith({ view: 'active' })
    // meta.label is shown over the folder; a row without one shows the folder's name.
    expect(screen.queryByText('app')).toBeNull()
    expect(screen.getByText('site')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Fix it' })).toHaveAttribute('href', '/sessions/42')
    expect(screen.getByRole('link', { name: 'cs-43' })).toHaveAttribute('href', '/sessions/43')

    fireEvent.click(screen.getByRole('button', { name: 'Ended' }))
    await screen.findByRole('option', { name: 'studio' })
    fireEvent.change(screen.getByLabelText('Machine'), { target: { value: '2' } })
    fireEvent.change(screen.getByLabelText('Origin'), { target: { value: 'external' } })
    await waitFor(() => expect(listSessions).toHaveBeenLastCalledWith(
      { view: 'ended', machine_id: 2, origin: 'external' }))

    fireEvent.change(screen.getByLabelText('Status'), { target: { value: 'idle' } })
    await waitFor(() => expect(listSessions).toHaveBeenLastCalledWith(
      { view: 'ended', machine_id: 2, state: 'idle', origin: 'external' }))
  })

  it('a row shows its fields', async () => {
    render(<MemoryRouter><Sessions /></MemoryRouter>)
    const link = await screen.findByRole('link', { name: 'Fix it' })
    const item = link.closest('li') as HTMLElement
    for (const text of ['platform', 'studio', '#1', 'opus / high', 'running']) {
      expect(within(item).getByText(text)).toBeInTheDocument()
    }
  })
})
