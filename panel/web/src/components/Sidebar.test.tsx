import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import type { SessionRow } from '@/api/sessions'
import type { Machine } from '@/api/machines'

const { listSessions, listMachines } = vi.hoisted(() => ({
  listSessions: vi.fn(),
  listMachines: vi.fn(),
}))
vi.mock('@/api/sessions', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/sessions')>()),
  // The list reads the page call; `listSessions` stays the spy on filter and rows.
  listSessionsPage: async (filter: unknown) => ({ sessions: await listSessions(filter), archived_count: 0 }),
}))
vi.mock('@/api/machines', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/machines')>()),
  listMachines,
}))

import App from '@/App'
import { Sidebar } from './Sidebar'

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

/** A window at least 768px wide: the shell's sidebar layout. */
function wide() {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: query === '(min-width: 768px)',
    media: query, onchange: null,
    addListener: () => {}, removeListener: () => {},
    addEventListener: () => {}, removeEventListener: () => {}, dispatchEvent: () => false,
  }))
}

function open(path: string) {
  window.history.pushState({}, '', path)
  return render(<App />)
}

beforeEach(() => {
  wide()
  listSessions.mockReset().mockResolvedValue([
    row({ id: 42 }),
    row({ id: 43, title: 'Other work' }),
  ])
  listMachines.mockReset().mockResolvedValue([machine(2, 'studio')])
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('Sidebar', () => {
  it('from 768 the sidebar lists sessions on every route', async () => {
    for (const path of ['/settings', '/machines', '/health']) {
      open(path)
      const sidebar = screen.getByRole('complementary', { name: 'Sidebar' })
      expect(await within(sidebar).findByRole('link', { name: 'Fix it' })).toHaveAttribute('href', '/sessions/42')
      // The screen keeps its own h1; the list's heading is an h2 under it.
      expect(within(sidebar).getByRole('heading', { level: 2, name: 'Sessions' })).toHaveClass('sr-only')
      // The one Primary nav is the sidebar's footer, and the brand row goes home.
      expect(within(sidebar).getByRole('navigation', { name: 'Primary' })).toBeInTheDocument()
      expect(screen.getAllByRole('navigation', { name: 'Primary' })).toHaveLength(1)
      expect(within(sidebar).getByRole('link', { name: 'Sessions home' })).toHaveAttribute('href', '/')
      cleanup()
    }
    // The same poll on every route (spec 7 delta 1): GET /api/sessions with
    // the default filter, nothing new.
    expect(listSessions).toHaveBeenCalledWith({ view: 'active' })
  })

  it('names the list the screen h1 on /, where the main panel is a placeholder', async () => {
    open('/')
    const sidebar = screen.getByRole('complementary', { name: 'Sidebar' })
    expect(within(sidebar).getByRole('heading', { level: 1, name: 'Sessions' })).toBeInTheDocument()
    expect(screen.getAllByRole('heading', { level: 1 })).toHaveLength(1)
    expect(screen.getByText('Pick a session')).toBeInTheDocument()
    // The list is drawn once, in the sidebar.
    expect(await screen.findAllByRole('link', { name: 'Fix it' })).toHaveLength(1)
  })

  it("marks the open session's row", async () => {
    render(
      <MemoryRouter initialEntries={['/sessions/42']}>
        <Sidebar />
      </MemoryRouter>,
    )
    expect(await screen.findByRole('link', { name: 'Fix it' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('link', { name: 'Other work' })).not.toHaveAttribute('aria-current')
  })

  it('Hide sidebar hides it and Show sidebar brings it back', async () => {
    open('/settings')
    await screen.findByRole('link', { name: 'Fix it' })
    fireEvent.change(screen.getByRole('searchbox', { name: 'Search sessions' }), { target: { value: 'other' } })

    fireEvent.click(screen.getByRole('button', { name: 'Hide sidebar' }))
    expect(screen.queryByRole('complementary', { name: 'Sidebar' })).toBeNull()
    expect(screen.queryByRole('link', { name: 'Other work' })).toBeNull()
    // Focus is not dropped: it lands on the button that undoes the hide.
    const showButton = screen.getByRole('button', { name: 'Show sidebar' })
    expect(document.activeElement).toBe(showButton)
    // The screen itself stays.
    expect(screen.getByRole('heading', { level: 1, name: 'Settings' })).toBeInTheDocument()

    fireEvent.click(showButton)
    expect(screen.getByRole('complementary', { name: 'Sidebar' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Show sidebar' })).toBeNull()
    expect(document.activeElement).toBe(screen.getByRole('button', { name: 'Hide sidebar' }))
    // The list kept its search across the hide.
    expect(screen.getByRole('searchbox', { name: 'Search sessions' })).toHaveValue('other')
    expect(screen.getAllByRole('link', { name: /work|Fix/ }).map((a) => a.textContent)).toEqual(['Other work'])
  })

  it('/ focuses the sidebar search from 768 (spec P7), and not while typing in a field', async () => {
    open('/settings')
    await screen.findByRole('link', { name: 'Fix it' })
    const search = screen.getByRole('searchbox', { name: 'Search sessions' })
    expect(search).toHaveAttribute('id', 'sessions-search')
    expect(document.activeElement).not.toBe(search)
    act(() => { fireEvent.keyDown(document.body, { key: '/' }) })
    expect(document.activeElement).toBe(search)
    // A `/` typed into the search itself is text, not the shortcut.
    act(() => { fireEvent.keyDown(search, { key: '/' }) })
    expect(document.activeElement).toBe(search)
    // With the sidebar hidden, `/` is not taken.
    act(() => { search.blur() })
    fireEvent.click(screen.getByRole('button', { name: 'Hide sidebar' }))
    const hidden = new KeyboardEvent('keydown', { key: '/', bubbles: true, cancelable: true })
    act(() => { document.body.dispatchEvent(hidden) })
    expect(hidden.defaultPrevented).toBe(false)
    expect(document.activeElement).not.toBe(search)
  })

  it('the New session key and the search name their shortcuts in a tooltip', async () => {
    open('/settings')
    await screen.findByRole('link', { name: 'Fix it' })
    const sidebar = screen.getByRole('complementary', { name: 'Sidebar' })
    act(() => { fireEvent.focus(within(sidebar).getByRole('link', { name: 'New session' })) })
    expect(await screen.findByRole('tooltip')).toHaveTextContent('New session (N)')
    act(() => { fireEvent.blur(within(sidebar).getByRole('link', { name: 'New session' })) })
    await waitFor(() => expect(screen.queryByRole('tooltip')).toBeNull())
    act(() => { fireEvent.focus(screen.getByRole('searchbox', { name: 'Search sessions' })) })
    expect(await screen.findByRole('tooltip')).toHaveTextContent('Search the sessions list (/)')
  })
})
