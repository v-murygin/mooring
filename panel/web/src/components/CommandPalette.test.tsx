import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'

import { CommandPalette } from './CommandPalette'
import { dropPaletteSessions } from '@/lib/paletteSessions'
import { publishSessionTabs } from './SessionTabs'
import { setPaletteOpen, useShortcuts } from '@/lib/shortcuts'

// cmdk measures a list with these, and jsdom has neither.
beforeEach(() => {
  globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver
  Element.prototype.scrollIntoView ??= () => {}
  dropPaletteSessions()
})

const row = (id: number, title: string, state = 'idle', extra: object = {}) => ({
  id, machine_id: 1, machine_name: 'studio', online: true, title, cwd: '/work/a', state, display_state: state,
  markers: [], meta: {}, ...extra,
})
const list = [row(1, 'Fix login'), row(2, 'Write docs', 'ended')]

function stub(detail: object | null = null) {
  const fetchMock = vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
    const ok = (b: unknown, s = 200) => new Response(JSON.stringify(b), { status: s })
    if (url.startsWith('/_api/sessions?')) return ok({ sessions: list })
    if (/^\/_api\/sessions\/\d+$/.test(url) && detail) return ok({ session: detail, events: [], answer: { buttons: [] } })
    if (init?.method === 'POST') return ok({ session: {} })
    return ok({}, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function Where() {
  useShortcuts()
  return <output>{useLocation().pathname}</output>
}
function mount(path = '/') {
  return render(
    <MemoryRouter initialEntries={[path]}>
      <Routes><Route path="*" element={<><Where /><CommandPalette /></>} /></Routes>
    </MemoryRouter>,
  )
}
const openIt = () => act(async () => { fireEvent.keyDown(document.body, { key: 'k', metaKey: true }) })

afterEach(() => {
  cleanup()
  setPaletteOpen(false)
  publishSessionTabs(null)
  vi.unstubAllGlobals()
})

describe('CommandPalette', () => {
  it('mod+K opens it and Esc closes it', async () => {
    stub()
    mount()
    expect(screen.queryByRole('combobox')).toBeNull()
    await openIt()
    expect(screen.getByRole('combobox', { name: 'Search sessions and actions' })).toBeInTheDocument()
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('combobox')).toBeNull())
  })

  it('typing filters the sessions and Enter opens the one selected', async () => {
    stub()
    mount()
    await openIt()
    await screen.findByText('Fix login')
    fireEvent.change(screen.getByRole('combobox'), { target: { value: 'docs' } })
    await waitFor(() => expect(screen.queryByText('Fix login')).toBeNull())
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'Enter' })
    await waitFor(() => expect(screen.getByRole('status').textContent).toBe('/sessions/2'))
  })

  it('an action runs: Theme Dark paints the page', async () => {
    stub()
    mount()
    await openIt()
    fireEvent.click(await screen.findByText('Theme: Dark'))
    expect(document.documentElement.classList.contains('dark')).toBe(true)
    await waitFor(() => expect(screen.queryByRole('combobox')).toBeNull())
    document.documentElement.classList.remove('dark')
  })

  it('session actions only appear on a session route', async () => {
    stub()
    mount('/')
    await openIt()
    await screen.findByText('Fix login')
    expect(screen.queryByText('Duplicate this session')).toBeNull()
    expect(screen.queryByText('Changes')).toBeNull()
  })

  it('on an ended session: Archive, Duplicate and Changes; Archive posts', async () => {
    const fetchMock = stub(row(2, 'Write docs', 'ended', { claude_session_id: 'abc' }))
    mount('/sessions/2')
    publishSessionTabs({ tab: 'chat', available: ['chat', 'changes'], openTab: vi.fn() })
    await openIt()
    expect(await screen.findByText('Duplicate this session')).toBeInTheDocument()
    expect(screen.queryByText('Fork this session')).toBeNull()
    expect(screen.getByText('Changes')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Archive this session'))
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, i]) => u === '/_api/sessions/2/archive' && i?.method === 'POST')).toBe(true))
  })

  it('Changes opens the tab through useSessionTabs', async () => {
    stub(row(1, 'Fix login'))
    const openTab = vi.fn()
    mount('/sessions/1')
    publishSessionTabs({ tab: 'chat', available: ['chat', 'changes'], openTab })
    await openIt()
    fireEvent.click(await screen.findByText('Changes'))
    expect(openTab).toHaveBeenCalledWith('changes')
  })

  it('Changes is not offered when the tab is not available', async () => {
    stub(row(1, 'Fix login'))
    mount('/sessions/1')
    publishSessionTabs({ tab: 'chat', available: ['chat'], openTab: vi.fn() })
    await openIt()
    await screen.findByText('Duplicate this session')
    expect(screen.queryByText('Changes')).toBeNull()
  })

  it('? opens the shortcuts sheet', async () => {
    stub()
    mount()
    await act(async () => { fireEvent.keyDown(document.body, { key: '?', shiftKey: true }) })
    expect(await screen.findByText('Keyboard shortcuts')).toBeInTheDocument()
    expect(screen.getByText('Next session in the list')).toBeInTheDocument()
  })
})
