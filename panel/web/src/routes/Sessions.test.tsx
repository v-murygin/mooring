import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import type { SessionRow } from '@/api/sessions'
import type { Machine } from '@/api/machines'
import { ApiError } from '@/api/client'

const { listSessions, listMachines, archiveEnded, archived } = vi.hoisted(() => ({
  listSessions: vi.fn(),
  listMachines: vi.fn(),
  archiveEnded: vi.fn(),
  archived: { count: 0 },
}))
// The page call is the one the list makes; `listSessions` stays the spy on the
// filter and on the rows, `archived.count` is core's archived_count.
vi.mock('@/api/sessions', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/sessions')>()),
  listSessionsPage: async (filter: unknown) => ({
    sessions: await listSessions(filter),
    archived_count: archived.count,
  }),
  archiveEnded,
}))
vi.mock('@/api/machines', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/machines')>()),
  listMachines,
}))

import { Sessions, SessionsPane } from './Sessions'

let store: Map<string, string>
// Node's own `localStorage` global shadows jsdom's and is unusable here.
function stubStorage() {
  store = new Map()
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => { store.set(k, v) },
    removeItem: (k: string) => { store.delete(k) },
  })
}

// lib/attention captures the page's own title once, on the first count, so it
// is set before any test renders a waiting row.
document.title = 'workflow'

function row(over: Partial<SessionRow>): SessionRow {
  return {
    id: 42, machine_id: 2, machine_name: 'studio', online: true, account: 1, origin: 'platform',
    title: 'Fix it', cwd: '/Users/me/Development/app', model: 'opus', effort: 'high',
    permission_mode: 'auto', state: 'running', display_state: 'running', needs_input_kind: null,
    markers: [], agent: 'claude', generation: 0, meta: {}, created_at: '2026-11-20T10:00:00Z',
    last_activity_at: '2026-11-20T10:05:00Z', ended_at: null, end_reason: null,
    tmux_name: 'cs-42', ...over,
  }
}

/** Picks Active, Ended or All, which sit in the Filters popover. */
async function showView(name: string) {
  if (!screen.queryByRole('group', { name: 'Sessions to show' })) {
    fireEvent.click(screen.getByRole('button', { name: 'Filters' }))
  }
  fireEvent.click(await screen.findByRole('button', { name }))
}

function machine(id: number, name: string): Machine {
  return {
    id, name, online: true, last_seen_at: null, agent_version: null, cswap_version: null,
    roots: null, accounts: null, agents: null, recent_folders: null, has_watchdog: false,
    non_ended_sessions: 0,
  }
}

beforeEach(() => {
  stubStorage()
  archived.count = 0
  archiveEnded.mockReset().mockResolvedValue({ archived: 2 })
  listSessions.mockReset().mockResolvedValue([
    row({ id: 42, meta: { label: 'Panel work' } }),
    row({ id: 43, title: null, cwd: '/Users/me/Development/site', origin: 'external',
          state: 'needs_input', display_state: 'needs_input' }),
  ])
  listMachines.mockReset().mockResolvedValue([{ ...machine(1, 'book'), online: false }, machine(2, 'studio')])
})

afterEach(() => { cleanup(); vi.unstubAllGlobals() })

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

    await showView('Ended')
    // Machine sits in the same popover; an offline machine says so in its option.
    await screen.findByRole('option', { name: 'studio' })
    expect(screen.getByRole('option', { name: 'All machines' })).toBeInTheDocument()
    expect(screen.getByRole('option', { name: 'book (offline)' })).toBeInTheDocument()
    fireEvent.change(screen.getByLabelText('Machine'), { target: { value: '2' } })
    // Show, Status and Origin sit behind the Filters button, open since Ended was picked.
    expect(screen.getByRole('option', { name: 'Needs input' })).toBeInTheDocument()
    expect(screen.queryByRole('option', { name: 'needs_input' })).toBeNull()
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
            markers: [{ id: 1, kind: 'question', request_id: 'req-1', text: 'Which way?\nmore' }] }),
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
    await showView('Ended')
    await waitFor(() => expect(listSessions).toHaveBeenLastCalledWith({ view: 'ended' }))
    await screen.findByText('No sessions match.')
    expect(screen.queryByRole('link', { name: 'Start a session' })).toBeNull()
  })

  it('Show archived (N) switches to the archived view', async () => {
    archived.count = 3
    listSessions.mockResolvedValue([row({ id: 80, title: 'Done one', state: 'ended', display_state: 'ended' })])
    render(<MemoryRouter><Sessions /></MemoryRouter>)
    await screen.findByRole('link', { name: 'Done one' })
    // Not in Active.
    expect(screen.queryByRole('button', { name: /Show archived/ })).toBeNull()
    await showView('Ended')
    fireEvent.click(await screen.findByRole('button', { name: 'Show archived (3)' }))
    await waitFor(() => expect(listSessions).toHaveBeenLastCalledWith({ view: 'archived' }))
    expect(await screen.findByText('Archived sessions')).toBeInTheDocument()
  })

  it("the archived view's rows are faded", async () => {
    listSessions.mockResolvedValue([row({
      id: 81, title: 'Old one', state: 'ended', display_state: 'ended', archived_at: '2026-11-20T12:00:00Z',
    })])
    render(<MemoryRouter initialEntries={['/?view=archived']}><Sessions /></MemoryRouter>)
    const link = await screen.findByRole('link', { name: 'Old one' })
    expect(listSessions).toHaveBeenLastCalledWith({ view: 'archived' })
    expect(link.closest('li')).toHaveAttribute('data-faded', 'true')
    expect(screen.getByRole('button', { name: 'Unarchive' })).toBeInTheDocument()
  })

  it('Archive all ended confirms with the count and posts', async () => {
    listSessions.mockResolvedValue([
      row({ id: 82, title: 'E1', state: 'ended', display_state: 'ended' }),
      row({ id: 83, title: 'E2', state: 'ended', display_state: 'ended' }),
    ])
    render(<MemoryRouter><Sessions /></MemoryRouter>)
    await screen.findByRole('link', { name: 'E1' })
    expect(screen.queryByRole('button', { name: 'Archive all ended' })).toBeNull()
    await showView('Ended')
    fireEvent.click(await screen.findByRole('button', { name: 'Archive all ended' }))
    expect(await screen.findByText('Archive 2 ended sessions?')).toBeInTheDocument()
    expect(archiveEnded).not.toHaveBeenCalled()
    fireEvent.click(screen.getByRole('button', { name: 'Archive' }))
    await waitFor(() => expect(archiveEnded).toHaveBeenCalledWith(undefined))
    // Core's count, not the dialog's (the mock answers 2; say a third ended meanwhile).
    expect(await screen.findByText('Archived 2 sessions')).toBeInTheDocument()
  })

  it('the real archived count is shown, not the dialog count', async () => {
    archiveEnded.mockResolvedValue({ archived: 3 })
    listSessions.mockResolvedValue([row({ id: 82, title: 'E1', state: 'ended', display_state: 'ended' })])
    render(<MemoryRouter><Sessions /></MemoryRouter>)
    await screen.findByRole('link', { name: 'E1' })
    await showView('Ended')
    fireEvent.click(await screen.findByRole('button', { name: 'Archive all ended' }))
    expect(await screen.findByText('Archive 1 ended session?')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Archive' }))
    expect(await screen.findByText('Archived 3 sessions')).toBeInTheDocument()
  })

  it('a failed archive-all error goes away on a view switch', async () => {
    archiveEnded.mockRejectedValue(new Error('boom'))
    listSessions.mockResolvedValue([row({ id: 82, title: 'E1', state: 'ended', display_state: 'ended' })])
    render(<MemoryRouter><Sessions /></MemoryRouter>)
    await screen.findByRole('link', { name: 'E1' })
    await showView('Ended')
    fireEvent.click(await screen.findByRole('button', { name: 'Archive all ended' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Archive' }))
    expect(await screen.findByText('Not archived - try again')).toBeInTheDocument()
    await showView('All')
    await waitFor(() => expect(screen.queryByText('Not archived - try again')).toBeNull())
  })

  it('Mark all read on an empty list writes nothing', async () => {
    listSessions.mockResolvedValue([])
    render(<MemoryRouter><Sessions /></MemoryRouter>)
    await screen.findByText('No sessions match.')
    fireEvent.click(screen.getByRole('button', { name: 'Filters' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Mark all read' }))
    expect(store.has('wm.seen')).toBe(false)
  })

  it('Mark all read clears every dot', async () => {
    store.set('wm.seen', JSON.stringify({ v: 1, since: '2026-11-20T10:00:00Z', ids: {} }))
    listSessions.mockResolvedValue([
      row({ id: 90, title: 'Fresh', state: 'idle', display_state: 'idle', last_activity_at: '2026-11-20T11:00:00Z' }),
      row({ id: 91, title: 'Fresher', state: 'idle', display_state: 'idle', last_activity_at: '2026-11-20T11:30:00Z' }),
    ])
    render(<MemoryRouter><Sessions /></MemoryRouter>)
    await screen.findByRole('link', { name: 'Fresh' })
    expect(screen.getAllByText('unread')).toHaveLength(2)
    fireEvent.click(screen.getByRole('button', { name: 'Filters' }))
    fireEvent.click(await screen.findByRole('button', { name: 'Mark all read' }))
    await waitFor(() => expect(screen.queryByText('unread')).toBeNull())
  })

  it('the search box carries the hook the / shortcut uses', async () => {
    render(<MemoryRouter><Sessions /></MemoryRouter>)
    expect(screen.getByRole('searchbox', { name: 'Search sessions' })).toHaveAttribute('id', 'sessions-search')
  })

  describe('machine groups fold', () => {
    const twoMachines = () => listSessions.mockResolvedValue([
      row({ id: 70, title: 'Studio one', state: 'idle', display_state: 'idle' }),
      row({ id: 71, title: 'Studio two' }),
      row({ id: 72, title: 'Book one', machine_id: 1, machine_name: 'book' }),
      row({ id: 73, title: 'Asking one', state: 'needs_input', display_state: 'needs_input' }),
    ])

    it('a header toggles its list and shows the row count while folded', async () => {
      twoMachines()
      render(<MemoryRouter><Sessions /></MemoryRouter>)
      const header = await screen.findByRole('button', { name: 'studio' })
      expect(header).toHaveAttribute('aria-expanded', 'true')
      const listId = header.getAttribute('aria-controls') as string
      fireEvent.click(header)
      expect(header).toHaveAttribute('aria-expanded', 'false')
      expect(document.getElementById(listId)).toBeNull()
      expect(screen.queryByRole('link', { name: 'Studio one' })).toBeNull()
      expect(screen.getByRole('button', { name: /^studio\s?2$/ })).toBeInTheDocument()
      expect(screen.getByRole('link', { name: 'Book one' })).toBeInTheDocument()
      fireEvent.click(screen.getByRole('button', { name: /^studio\s?2$/ }))
      expect(screen.getByRole('link', { name: 'Studio one' })).toBeInTheDocument()
    })

    it('stays folded after a remount', async () => {
      twoMachines()
      const first = render(<MemoryRouter><Sessions /></MemoryRouter>)
      fireEvent.click(await screen.findByRole('button', { name: 'studio' }))
      first.unmount()
      render(<MemoryRouter><Sessions /></MemoryRouter>)
      expect(await screen.findByRole('button', { name: /^studio\s?2$/ })).toHaveAttribute('aria-expanded', 'false')
      expect(screen.queryByRole('link', { name: 'Studio one' })).toBeNull()
      expect(await screen.findByRole('link', { name: 'Book one' })).toBeInTheDocument()
    })

    it('Needs you has no fold button', async () => {
      twoMachines()
      render(<MemoryRouter><Sessions /></MemoryRouter>)
      await screen.findByRole('link', { name: 'Asking one' })
      expect(screen.queryByRole('button', { name: /Needs you/ })).toBeNull()
    })

    it('the group of the open session is expanded even when stored as folded', async () => {
      twoMachines()
      store.set('wm.sessions.collapsed', JSON.stringify([1, 2]))
      render(<MemoryRouter><SessionsPane variant="sidebar" currentId={71} /></MemoryRouter>)
      expect(await screen.findByRole('link', { name: 'Studio two' })).toBeInTheDocument()
      expect(screen.getByRole('button', { name: 'studio' })).toHaveAttribute('aria-expanded', 'true')
      expect(screen.getByRole('button', { name: /^book\s?1$/ })).toHaveAttribute('aria-expanded', 'false')
      expect(screen.queryByRole('link', { name: 'Book one' })).toBeNull()
    })

    it('a stored value that is not a list of ids folds nothing', async () => {
      for (const bad of ['{"1": true}', '7', '"1"', 'null']) {
        twoMachines()
        store.set('wm.sessions.collapsed', bad)
        const view = render(<MemoryRouter><Sessions /></MemoryRouter>)
        expect(await screen.findByRole('link', { name: 'Book one' })).toBeInTheDocument()
        fireEvent.click(screen.getByRole('button', { name: 'book' }))
        expect(JSON.parse(store.get('wm.sessions.collapsed') as string)).toEqual([1])
        view.unmount()
      }
    })
  })
})
