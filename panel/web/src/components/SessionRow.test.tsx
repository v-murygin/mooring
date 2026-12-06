import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import type { SessionRow as Row } from '@/api/sessions'
import { SessionRow } from './SessionRow'

const { archiveSession, unarchiveSession } = vi.hoisted(() => ({
  archiveSession: vi.fn(),
  unarchiveSession: vi.fn(),
}))
vi.mock('@/api/sessions', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/sessions')>()),
  archiveSession,
  unarchiveSession,
}))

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

beforeEach(stubStorage)

function row(over: Partial<Row> = {}): Row {
  return {
    id: 42, machine_id: 2, machine_name: 'studio', online: true, account: 1, origin: 'platform',
    title: 'Fix it', cwd: '/Users/me/Development/app', model: 'opus', effort: 'high',
    permission_mode: 'auto', state: 'running', display_state: 'running', needs_input_kind: null,
    markers: [], agent: 'claude', generation: 0, meta: {}, created_at: '2026-11-20T10:00:00Z',
    last_activity_at: '2026-11-20T10:05:00Z', ended_at: null, end_reason: null,
    tmux_name: 'cs-42', ...over,
  }
}

function show(r: Row, current = false, extra: { unread?: boolean; onChanged?: () => void } = {}) {
  render(<MemoryRouter><ul><SessionRow row={r} current={current} {...extra} /></ul></MemoryRouter>)
  return screen.getByRole('listitem')
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  archiveSession.mockReset().mockResolvedValue({})
  unarchiveSession.mockReset().mockResolvedValue({})
})

describe('SessionRow', () => {
  it('one link covers the row and is named by the title', () => {
    const item = show(row())
    const links = screen.getAllByRole('link')
    expect(links).toHaveLength(1)
    expect(links[0]).toHaveAccessibleName('Fix it')
    expect(links[0]).toHaveAttribute('href', '/sessions/42')
    // The stretched box over the whole row, which is the positioned parent.
    expect(links[0].className).toContain('after:absolute')
    expect(links[0].className).toContain('after:inset-0')
    expect(item.className).toContain('relative')
    expect(links[0]).not.toHaveAttribute('aria-current')
  })

  it('a needs input row shows the first line of its question', () => {
    const item = show(row({
      state: 'needs_input', display_state: 'needs_input',
      markers: [{ id: 3, kind: 'question', request_id: 'req-1', text: 'Which layout should the iPad use?\n1. Split' }],
    }))
    const line = screen.getByText('Which layout should the iPad use?')
    expect(line.className).toContain('text-st-blocked')
    expect(screen.queryByText(/1\. Split/)).toBeNull()
    expect(item).toHaveAttribute('data-state', 'needs_input')
  })

  it('a needs-input row swaps its time for the dot and says needs input', () => {
    const item = show(row({
      state: 'needs_input', display_state: 'needs_input',
      markers: [{ id: 3, kind: 'question', request_id: 'req-1', text: 'Which way?' }],
    }))
    // The orange dot, named for the reader; the time stays in the title.
    const dot = item.querySelector('[data-lamp]')
    expect(dot).toHaveAttribute('data-lamp', 'blocked')
    expect(within(item).getByText('needs input')).toHaveClass('sr-only')
    expect(dot?.parentElement).toHaveAttribute('title', expect.stringMatching(/^Last activity \d/))
    // The clock is not drawn beside the dot.
    expect(item.querySelector('[aria-hidden="true"].num')).toBeNull()
  })

  it('a running row shimmers its title and says running', () => {
    const item = show(row({ markers: [{ id: 3, kind: 'question', request_id: 'req-1', text: 'stale text' }] }))
    expect(screen.queryByText('stale text')).toBeNull()
    const link = screen.getByRole('link', { name: 'Fix it' })
    expect(link.querySelector('[data-shimmer]')).toHaveTextContent('Fix it')
    expect(within(item).getByText('running')).toHaveClass('sr-only')
    expect(item.querySelector('[data-lamp]')).toBeNull()
    expect(item).toHaveAttribute('data-faded', 'false')
  })

  it('the origin is a word for the reader beside its icon', () => {
    show(row({ origin: 'external' }))
    const word = screen.getByText('external')
    expect(word).toHaveClass('sr-only')
  })

  it('an ended row is faded', () => {
    const item = show(row({ state: 'ended', display_state: 'ended' }))
    expect(item).toHaveAttribute('data-faded', 'true')
    expect(screen.getByRole('link', { name: 'Fix it' })).toHaveClass('text-muted-foreground')
    expect(screen.getByRole('link', { name: 'Fix it' }).querySelector('[data-shimmer]')).toBeNull()
    expect(within(item).getByText('ended')).toHaveClass('sr-only')
  })

  it("an offline machine's row is faded and says offline", () => {
    const item = show(row({ online: false, display_state: 'unknown - machine offline' }))
    expect(item).toHaveAttribute('data-faded', 'true')
    expect(item).toHaveAttribute('data-state', 'unknown - machine offline')
    // The word is visible, in the warn tone; no shimmer for a Mac that is gone.
    const word = within(item).getByText('offline')
    expect(word).not.toHaveClass('sr-only')
    expect(word.className).toContain('text-st-warn')
    expect(item.querySelector('[data-shimmer]')).toBeNull()
  })

  it('right-click opens the row menu', async () => {
    const writeText = vi.fn().mockResolvedValue(undefined)
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
    show(row())
    fireEvent.contextMenu(screen.getByRole('link', { name: 'Fix it' }))
    const menu = await screen.findByRole('menu')
    expect(within(menu).getAllByRole('menuitem').map((m) => m.textContent)).toEqual(
      ['Open', 'Open in new tab', 'Copy session id', 'Copy folder path'])
    // Local only: the id is copied, no request is made.
    fireEvent.click(within(menu).getByRole('menuitem', { name: 'Copy session id' }))
    expect(writeText).toHaveBeenCalledWith('cs-42')
    expect(screen.queryByRole('menu')).toBeNull()
    // The menu has closed, so the row says the copy landed.
    expect(await screen.findByRole('status')).toHaveTextContent('Copied session id')
    vi.unstubAllGlobals()
  })

  it('a refused copy from the row menu says so, not "Copied"', async () => {
    const writeText = vi.fn().mockRejectedValue(new Error('denied'))
    vi.stubGlobal('navigator', { ...navigator, clipboard: { writeText } })
    show(row())
    fireEvent.contextMenu(screen.getByRole('link', { name: 'Fix it' }))
    fireEvent.click(within(await screen.findByRole('menu')).getByRole('menuitem', { name: 'Copy folder path' }))
    expect(writeText).toHaveBeenCalledWith('/Users/me/Development/app')
    await waitFor(() => expect(screen.getByRole('status')).toHaveTextContent('Not copied'))
    expect(screen.queryByText(/Copied/)).toBeNull()
    vi.unstubAllGlobals()
  })

  it('the current row is marked for the reader', () => {
    show(row(), true)
    expect(screen.getByRole('link', { name: 'Fix it' })).toHaveAttribute('aria-current', 'page')
  })

  it('an unread idle row shows the blue dot and says unread', () => {
    const item = show(row({ state: 'idle', display_state: 'idle' }), false, { unread: true })
    expect(item.querySelector('[data-lamp="running"]')).not.toBeNull()
    expect(within(item).getByText('unread')).toHaveClass('sr-only')
    // The time is still there.
    expect(item.querySelector('.num')).not.toBeNull()
  })

  it('a read row has no dot', () => {
    const item = show(row({ state: 'idle', display_state: 'idle' }))
    expect(item.querySelector('[data-lamp]')).toBeNull()
    expect(within(item).queryByText('unread')).toBeNull()
  })

  it('a needs-input row shows orange, not blue', () => {
    const item = show(
      row({ state: 'needs_input', display_state: 'needs_input', markers: [{ id: 3, kind: 'question', request_id: 'req-1', text: 'Which way?' }] }),
      false, { unread: true },
    )
    expect(item.querySelector('[data-lamp="blocked"]')).not.toBeNull()
    expect(item.querySelector('[data-lamp="running"]')).toBeNull()
    expect(within(item).queryByText('unread')).toBeNull()
  })

  it('a row with a draft shows the draft mark', () => {
    store.set('wm.draft.42', JSON.stringify({ text: 'half a thought', at: Date.now() }))
    const item = show(row({ state: 'idle', display_state: 'idle' }))
    expect(within(item).getByText('draft')).toHaveClass('sr-only')
    cleanup()
    const plain = show(row({ id: 43, state: 'idle', display_state: 'idle' }))
    expect(within(plain).queryByText('draft')).toBeNull()
  })

  it('right-click offers Archive on an ended row and Unarchive on an archived one', async () => {
    const onChanged = vi.fn()
    const item = show(row({ state: 'ended', display_state: 'ended' }), false, { onChanged })
    fireEvent.contextMenu(item)
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Archive' }))
    await waitFor(() => expect(archiveSession).toHaveBeenCalledWith(42))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
    cleanup()

    const gone = show(row({ id: 44, state: 'ended', display_state: 'ended', archived_at: '2026-11-20T12:00:00Z' }))
    fireEvent.contextMenu(gone)
    expect(await screen.findByRole('menuitem', { name: 'Unarchive' })).toBeInTheDocument()
    expect(screen.queryByRole('menuitem', { name: 'Archive' })).toBeNull()
    cleanup()

    // A running row cannot be archived.
    const live = show(row({ id: 45 }))
    fireEvent.contextMenu(live)
    await screen.findByRole('menuitem', { name: 'Open' })
    expect(screen.queryByRole('menuitem', { name: 'Archive' })).toBeNull()
  })

  it('a refused archive says so on the row', async () => {
    archiveSession.mockRejectedValue(new Error('409'))
    const item = show(row({ state: 'ended', display_state: 'ended' }))
    fireEvent.contextMenu(item)
    fireEvent.click(await screen.findByRole('menuitem', { name: 'Archive' }))
    expect(await screen.findByText('Not archived')).toBeInTheDocument()
  })

  it('shows a pull request chip that links out without opening the session', () => {
    const pr = { number: 123, url: 'https://github.com/o/r/pull/123', state: 'open' as const,
      checks: 'failing' as const, conflict: false, review: 'none' as const }
    show(row({ pr, pr_status: 'checks_failing' }))
    const chip = screen.getByRole('link', { name: 'Pull request #123: CI failing' })
    expect(chip).toHaveTextContent('#123')
    expect(chip).toHaveAttribute('href', 'https://github.com/o/r/pull/123')
    expect(chip).toHaveAttribute('target', '_blank')
    expect(chip).toHaveAttribute('rel', 'noreferrer')
    expect(chip.className).toContain('text-st-bad')
    expect(chip.className).toContain('z-[2]')
    expect(chip.className).toContain('coarse:min-h-11')
  })

  it('has no pull request chip without a pull request', () => {
    show(row({ pr: null, pr_status: null }))
    expect(screen.queryByRole('link', { name: /Pull request/ })).toBeNull()
  })
})
