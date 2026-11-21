import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import type { SessionRow } from '@/api/sessions'
import type { Machine } from '@/api/machines'
import { ApiError } from '@/api/client'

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

// lib/attention captures the page's own title once, on the first count, so it
// is set before any test renders a waiting row.
document.title = 'workflow'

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
  listMachines.mockReset().mockResolvedValue([{ ...machine(1, 'book'), online: false }, machine(2, 'studio')])
})

afterEach(cleanup)

describe('Sessions', () => {
  it('shows the unreachable banner and no list or empty state when core does not answer', async () => {
    listSessions.mockReset().mockRejectedValue(new ApiError('error', 502))
    render(<MemoryRouter><Sessions /></MemoryRouter>)
    expect(await screen.findByText('core is not answering')).toBeInTheDocument()
    expect(screen.queryByText('No sessions match.')).toBeNull()
    expect(screen.queryByText('Panel work')).toBeNull()
  })

  it('shows the misconfigured banner when core rejects the panel token', async () => {
    listSessions.mockReset().mockRejectedValue(new ApiError('error', 503))
    render(<MemoryRouter><Sessions /></MemoryRouter>)
    expect(await screen.findByText('Panel misconfigured')).toBeInTheDocument()
    expect(screen.queryByText('No sessions match.')).toBeNull()
  })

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
    // Machine is the switcher; an offline machine says so in its option.
    await screen.findByRole('option', { name: 'studio' })
    expect(screen.getByRole('option', { name: 'All machines' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'book (offline)' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Machine'), { target: { value: '2' } })
    // Status and Origin sit behind the Filters button.
    expect(screen.queryByLabelText('Origin')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Filters' }))
    fireEvent.change(await screen.findByLabelText('Origin'), { target: { value: 'external' } })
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

  it("rows group by machine after Needs you, in core's order", async () => {
    listSessions.mockResolvedValue([
      row({ id: 50, title: 'Calm one', state: 'idle', display_state: 'idle' }),
      row({ id: 51, title: 'Book one', machine_id: 1, machine_name: 'book', online: false,
            display_state: 'unknown - machine offline' }),
      row({ id: 52, title: 'Asking one', state: 'needs_input', display_state: 'needs_input',
            markers: [{ id: 1, kind: 'question', text: 'Which way?\nmore' }] }),
      row({ id: 53, title: 'Busy one' }),
    ])
    render(<MemoryRouter><Sessions /></MemoryRouter>)
    const asking = await screen.findByRole('link', { name: 'Asking one' })
    const needs = screen.getByRole('heading', { name: /Needs you/ })
    expect(needs).toHaveTextContent('Needs you1')
    expect(within(needs.closest('section') as HTMLElement).getByRole('link')).toBe(asking)
    // Needs you first, then one group per machine in the order its first row
    // came; an offline machine says so in its header.
    const names = screen.getAllByRole('heading', { level: 2 }).map((h) => h.textContent)
    expect(names).toEqual(['Needs you1', 'studio', 'book (offline)'])
    const studio = screen.getByRole('heading', { level: 2, name: 'studio' }).closest('section') as HTMLElement
    expect(within(studio).getAllByRole('link').map((a) => a.textContent)).toEqual(['Calm one', 'Busy one'])
    const links = screen.getAllByRole('link').map((a) => a.textContent)
    expect(links).toEqual(['Asking one', 'Calm one', 'Busy one', 'Book one'])
  })

  it('search filters the loaded rows', async () => {
    listSessions.mockResolvedValue([
      row({ id: 60, title: 'Release notes', cwd: '/Users/me/Development/site' }),
      row({ id: 61, title: 'Fix login', machine_id: 1, machine_name: 'book' }),
      row({ id: 62, title: null, cwd: '/Users/me/Development/panel' }),
    ])
    render(<MemoryRouter><Sessions /></MemoryRouter>)
    await screen.findByRole('link', { name: 'Release notes' })
    const box = screen.getByRole('searchbox', { name: 'Search sessions' })
    // By machine, case-insensitive.
    fireEvent.change(box, { target: { value: 'BOOK' } })
    expect(screen.getAllByRole('link').map((a) => a.textContent)).toEqual(['Fix login'])
    // By folder: the untitled row matches on its project's folder.
    fireEvent.change(box, { target: { value: 'panel' } })
    expect(screen.getAllByRole('link').map((a) => a.textContent)).toEqual(['cs-62'])
    fireEvent.change(box, { target: { value: 'nothing like it' } })
    expect(screen.getByText('No sessions match.')).toBeInTheDocument()
    // A search is a filter: nothing to start from here.
    expect(screen.queryByRole('link', { name: 'Start a session' })).toBeNull()
    // Presentation only: no new request for any of it.
    expect(listSessions).toHaveBeenCalledTimes(1)
  })

  it('the tab title counts sessions waiting on you', async () => {
    listSessions.mockResolvedValue([
      row({ id: 70, state: 'needs_input', display_state: 'needs_input' }),
      row({ id: 71, title: 'Other', state: 'needs_input', display_state: 'needs_input' }),
      row({ id: 72, title: 'Calm', state: 'idle', display_state: 'idle' }),
    ])
    const { unmount } = render(<MemoryRouter><Sessions /></MemoryRouter>)
    await waitFor(() => expect(document.title).toBe('(2) workflow'))
    unmount()
    expect(document.title).toBe('workflow')
  })

  it('from 768 the main panel asks for a pick and offers a start', async () => {
    vi.stubGlobal('matchMedia', (query: string) => ({
      matches: query === '(min-width: 768px)',
      media: query, onchange: null,
      addListener: () => {}, removeListener: () => {},
      addEventListener: () => {}, removeEventListener: () => {}, dispatchEvent: () => false,
    }))
    render(<MemoryRouter><Sessions /></MemoryRouter>)
    expect(screen.getByText('Pick a session')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Start a session' })).toHaveAttribute('href', '/new')
    // The list is the sidebar's from 768, never a second copy here.
    expect(screen.queryByRole('searchbox')).toBeNull()
    expect(listSessions).not.toHaveBeenCalled()
    vi.unstubAllGlobals()
  })

  it('the empty Active view links to New session', async () => {
    listSessions.mockResolvedValue([])
    render(<MemoryRouter><Sessions /></MemoryRouter>)
    expect(await screen.findByText('No sessions match.')).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Start a session' })).toHaveAttribute('href', '/new')

    // A filter set: nothing to start from here, so no link.
    fireEvent.click(screen.getByRole('button', { name: 'Ended' }))
    await waitFor(() => expect(listSessions).toHaveBeenLastCalledWith({ view: 'ended' }))
    await screen.findByText('No sessions match.')
    expect(screen.queryByRole('link', { name: 'Start a session' })).toBeNull()
  })
})
