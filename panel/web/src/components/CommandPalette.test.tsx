import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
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
  markers: [], meta: {}, agent: 'claude', ...extra,
})
const list = [row(1, 'Fix login'), row(2, 'Write docs', 'ended')]
// The fork dialog offers this Mac's models.
const MACHINE = {
  id: 1, name: 'studio', online: true, accounts: null, recent_folders: [], non_ended_sessions: 1,
  agents: [{
    agent: 'claude', version: '2.1.0', signed_in: true, default_model: 'opus',
    models: [
      { value: 'opus', label: 'Opus', efforts: ['low', 'high'] },
      { value: 'sonnet', label: 'Sonnet', efforts: ['low', 'high'] },
    ],
    modes: ['ask', 'auto_edit', 'plan', 'auto', 'allowed_only', 'full'],
    capabilities: {},
  }],
}

function stub(detail: object | null = null) {
  const fetchMock = vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
    const ok = (b: unknown, s = 200) => new Response(JSON.stringify(b), { status: s })
    if (url.startsWith('/_api/sessions?')) return ok({ sessions: list })
    if (url === '/_api/machines') return ok({ machines: [MACHINE] })
    if (/^\/_api\/sessions\/\d+$/.test(url) && detail) return ok({ session: detail, events: [], answer: { buttons: [] } })
    if (url === '/_api/sessions' && init?.method === 'POST') return ok({ session_id: 77, command_id: 'c-1' }, 201)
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
  it('mod+K opens it and Esc closes it, with focus back where it was', async () => {
    stub()
    mount()
    const before = document.body.appendChild(document.createElement('button'))
    before.focus()
    expect(screen.queryByRole('combobox')).toBeNull()
    await openIt()
    expect(screen.getByRole('combobox', { name: 'Search sessions and actions' })).toBeInTheDocument()
    fireEvent.keyDown(screen.getByRole('combobox'), { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('combobox')).toBeNull())
    await waitFor(() => expect(document.activeElement).toBe(before))
    before.remove()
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

  it('Schedules opens the schedules list', async () => {
    stub()
    mount()
    await openIt()
    fireEvent.click(await screen.findByText('Schedules'))
    await waitFor(() => expect(screen.getByRole('status').textContent).toBe('/schedules'))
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
    const fetchMock = stub(row(2, 'Write docs', 'ended', { agent_session_id: 'abc' }))
    mount('/sessions/2')
    publishSessionTabs({ tab: 'chat', available: ['chat', 'changes'], openTab: vi.fn() })
    await openIt()
    expect(await screen.findByText('Duplicate this session')).toBeInTheDocument()
    expect(screen.getByText('Fork this session')).toBeInTheDocument()
    expect(screen.getByText('Changes')).toBeInTheDocument()
    fireEvent.click(screen.getByText('Archive this session'))
    await waitFor(() => expect(fetchMock.mock.calls.some(([u, i]) => u === '/_api/sessions/2/archive' && i?.method === 'POST')).toBe(true))
  })

  it("Fork opens Session info's fork dialog on the session read, and it goes once the fork opens", async () => {
    const fetchMock = stub(row(2, 'Write docs', 'ended', {
      agent_session_id: 'abc', model: 'sonnet', effort: 'low', permission_mode: 'plan',
    }))
    mount('/sessions/2')
    await openIt()
    fireEvent.click(await screen.findByText('Fork this session'))
    // The palette shuts; the one fork dialog opens, preset from the source.
    const dialog = await screen.findByRole('dialog', { name: 'Fork cs-2' })
    expect(screen.queryByRole('combobox', { name: 'Search sessions and actions' })).toBeNull()
    // Once the Mac's models are read.
    await waitFor(() => expect(screen.getByLabelText('Model')).toHaveValue('sonnet'))
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'try the other way' } })
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    await waitFor(() => expect(screen.getByRole('status').textContent).toBe('/sessions/77'))
    const create = fetchMock.mock.calls.find(([u, i]) => u === '/_api/sessions' && i?.method === 'POST')
    expect(JSON.parse(String(create?.[1]?.body))).toMatchObject({
      fork_from: 2, model: 'sonnet', effort: 'low', permission_mode: 'plan', prompt: 'try the other way',
    })
    // On the new session, the dialog does not come back.
    await waitFor(() => expect(dialog).not.toBeInTheDocument())
    expect(screen.queryByRole('dialog')).toBeNull()
  })

  it('Fork is not offered for a session with no conversation yet', async () => {
    stub(row(1, 'Fix login'))
    mount('/sessions/1')
    await openIt()
    await screen.findByText('Duplicate this session')
    expect(screen.queryByText('Fork this session')).toBeNull()
  })

  it('Cancel in the fork dialog starts nothing', async () => {
    const fetchMock = stub(row(2, 'Write docs', 'ended', { agent_session_id: 'abc' }))
    mount('/sessions/2')
    const before = document.body.appendChild(document.createElement('button'))
    before.focus()
    await openIt()
    fireEvent.click(await screen.findByText('Fork this session'))
    fireEvent.click(within(await screen.findByRole('dialog', { name: 'Fork cs-2' })).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(fetchMock.mock.calls.some(([u, i]) => u === '/_api/sessions' && i?.method === 'POST')).toBe(false)
    expect(screen.getByRole('status').textContent).toBe('/sessions/2')
    // Focus goes back where it was before the palette, not to the gone palette input.
    await waitFor(() => expect(document.activeElement).toBe(before))
    before.remove()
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
