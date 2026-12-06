import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

import type { SessionRow } from '@/api/sessions'
import { ChangesView } from './ChangesView'

function row(over: Partial<SessionRow> = {}): SessionRow {
  return {
    id: 42, machine_id: 2, machine_name: 'studio', online: true, account: 1, origin: 'platform',
    title: 'Fix it', cwd: '/Users/me/app', model: 'opus', effort: 'high', permission_mode: 'auto',
    state: 'running', display_state: 'running', needs_input_kind: null, markers: [], agent: 'claude',
    generation: 1, meta: {}, created_at: '2026-11-20T10:00:00Z', last_activity_at: null,
    ended_at: null, end_reason: null, tmux_name: 'cs-42', ...over,
  }
}

const CHANGES = {
  repo: '/Users/me/app', branch: 'feat/x', head: '23e5692a1b2c', truncated: false,
  files: [
    { path: 'src/lib/drafts.ts', status: 'M', added: 96, removed: 18, binary: false },
    { path: 'notes.md', status: '?', added: 4, removed: 0, binary: false },
    { path: 'public/icon.png', status: 'M', added: null, removed: null, binary: true },
  ],
}

const DIFF = [
  'diff --git a/src/lib/drafts.ts b/src/lib/drafts.ts', '--- a/src/lib/drafts.ts', '+++ b/src/lib/drafts.ts',
  '@@ -12,2 +12,2 @@', ' const A = 1', '-const MAX = 4096', '+const MAX = 8192', '',
].join('\n')

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })

let changes: () => Response
let diff: (path: string) => Response
const fetchMock = vi.fn()
const changeCalls = () => fetchMock.mock.calls.filter(([u]) => String(u) === '/_api/sessions/42/changes').length

function stubWidth(wide: boolean) {
  vi.stubGlobal('matchMedia', (query: string) => ({
    matches: wide && query === '(min-width: 768px)',
    media: query, onchange: null,
    addListener: () => {}, removeListener: () => {},
    addEventListener: () => {}, removeEventListener: () => {}, dispatchEvent: () => false,
  }))
}

beforeEach(() => {
  changes = () => json(CHANGES)
  diff = (path) => json({ path, text: DIFF, truncated: false, binary: false })
  fetchMock.mockReset().mockImplementation(async (url: string) => {
    if (url === '/_api/sessions/42/changes') return changes()
    if (url.startsWith('/_api/sessions/42/diff?path=')) {
      return diff(decodeURIComponent(url.slice('/_api/sessions/42/diff?path='.length)))
    }
    return json({}, 404)
  })
  vi.stubGlobal('fetch', fetchMock)
  stubWidth(false)
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('ChangesView', () => {
  it('lists the changed files with their counts under the repo, branch and summary', async () => {
    render(<ChangesView session={row()} />)
    expect(await screen.findByText('3 files, +100 -18')).toBeInTheDocument()
    expect(screen.getByText('app')).toBeInTheDocument()
    expect(screen.getByText('feat/x')).toBeInTheDocument()
    const drafts = screen.getByRole('button', { name: /src\/lib\/drafts\.ts/ })
    expect(drafts).toHaveTextContent('M')
    expect(within(drafts).getByText('+96')).toBeInTheDocument()
    expect(within(drafts).getByText('-18')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: /notes\.md/ })).toHaveTextContent('?')
    expect(screen.getByRole('button', { name: /public\/icon\.png/ })).toHaveTextContent('binary')
  })

  it('a tap shows the file diff with line numbers, and a second tap folds it', async () => {
    render(<ChangesView session={row()} />)
    const file = await screen.findByRole('button', { name: /src\/lib\/drafts\.ts/ })
    expect(file).toHaveAttribute('aria-expanded', 'false')
    fireEvent.click(file)
    expect(file).toHaveAttribute('aria-expanded', 'true')
    expect(await screen.findByText('const MAX = 8192')).toBeInTheDocument()
    expect(screen.getByText('const MAX = 4096')).toBeInTheDocument()
    expect(screen.getByText('@@ -12,2 +12,2 @@')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledWith('/_api/sessions/42/diff?path=src%2Flib%2Fdrafts.ts', expect.anything())
    fireEvent.click(file)
    expect(screen.queryByText('const MAX = 8192')).toBeNull()
  })

  it('opens one diff at a time on a phone and several from 768', async () => {
    render(<ChangesView session={row()} />)
    const drafts = await screen.findByRole('button', { name: /src\/lib\/drafts\.ts/ })
    const notes = screen.getByRole('button', { name: /notes\.md/ })
    fireEvent.click(drafts)
    fireEvent.click(notes)
    expect(drafts).toHaveAttribute('aria-expanded', 'false')
    expect(notes).toHaveAttribute('aria-expanded', 'true')
    cleanup()

    stubWidth(true)
    render(<ChangesView session={row()} />)
    const drafts2 = await screen.findByRole('button', { name: /src\/lib\/drafts\.ts/ })
    const notes2 = screen.getByRole('button', { name: /notes\.md/ })
    fireEvent.click(drafts2)
    fireEvent.click(notes2)
    expect(drafts2).toHaveAttribute('aria-expanded', 'true')
    expect(notes2).toHaveAttribute('aria-expanded', 'true')
  })

  it('says a cut diff and a binary file', async () => {
    diff = (path) => path === 'public/icon.png'
      ? json({ path, text: 'Binary files differ\n', truncated: false, binary: true })
      : json({ path, text: DIFF, truncated: true, binary: false })
    stubWidth(true)
    render(<ChangesView session={row()} />)
    fireEvent.click(await screen.findByRole('button', { name: /src\/lib\/drafts\.ts/ }))
    expect(await screen.findByText('Diff cut at 512 KB - open it in the terminal')).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: /public\/icon\.png/ }))
    expect(await screen.findByText('Binary file - no text to show')).toBeInTheDocument()
  })

  it('says when the folder is not a git repository, or nothing changed', async () => {
    changes = () => json({ detail: 'not_a_repo' }, 409)
    render(<ChangesView session={row()} />)
    expect(await screen.findByText('Not a git repository')).toBeInTheDocument()
    cleanup()

    changes = () => json({ ...CHANGES, files: [] })
    render(<ChangesView session={row()} />)
    expect(await screen.findByText('No changes')).toBeInTheDocument()
  })

  it('says the Mac is offline, or did not answer, and Refresh asks again', async () => {
    changes = () => json({ detail: 'machine offline' }, 503)
    render(<ChangesView session={row()} offlineHelp={<button type="button">What to check</button>} />)
    expect(await screen.findByText('The changes show when the Mac is back')).toBeInTheDocument()
    // Offline is the chat's empty state with What to check, and nothing to refresh.
    expect(screen.getByRole('button', { name: 'What to check' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Refresh' })).toBeNull()
    cleanup()

    changes = () => json({ detail: 'machine did not answer' }, 504)
    render(<ChangesView session={row()} />)
    expect(await screen.findByText('No answer from the Mac - Refresh')).toBeInTheDocument()
    changes = () => json(CHANGES)
    fireEvent.click(screen.getByRole('button', { name: 'Refresh' }))
    expect(await screen.findByText('3 files, +100 -18')).toBeInTheDocument()
  })

  it('refreshes when the session moves to idle or ended, not on every new row', async () => {
    const view = render(<ChangesView session={row()} />)
    await screen.findByText('3 files, +100 -18')
    expect(changeCalls()).toBe(1)
    view.rerender(<ChangesView session={row({ last_activity_at: '2026-11-20T10:01:00Z' })} />)
    view.rerender(<ChangesView session={row({ state: 'idle', display_state: 'idle' })} />)
    await waitFor(() => expect(changeCalls()).toBe(2))
    view.rerender(<ChangesView session={row({ state: 'idle', display_state: 'idle', last_activity_at: 'x' })} />)
    view.rerender(<ChangesView session={row({ state: 'ended', display_state: 'ended' })} />)
    await waitFor(() => expect(changeCalls()).toBe(3))
  })

  it('refreshes every 30 s while running, and not while idle', async () => {
    vi.useFakeTimers({ shouldAdvanceTime: true })
    try {
      const view = render(<ChangesView session={row()} />)
      await screen.findByText('3 files, +100 -18')
      await act(async () => { await vi.advanceTimersByTimeAsync(30_000) })
      expect(changeCalls()).toBe(2)
      view.rerender(<ChangesView session={row({ state: 'idle', display_state: 'idle' })} />)
      await waitFor(() => expect(changeCalls()).toBe(3))
      await act(async () => { await vi.advanceTimersByTimeAsync(60_000) })
      expect(changeCalls()).toBe(3)
    } finally {
      vi.useRealTimers()
    }
  })

  it('says a code the panel has no words for as a refusal, not as the code', async () => {
    changes = () => json({ detail: 'unknown_op' }, 409)
    render(<ChangesView session={row()} />)
    expect(await screen.findByText('The Mac refused it - Refresh')).toBeInTheDocument()
    expect(screen.queryByText('unknown_op')).toBeNull()
    cleanup()
    // A sentence is said as it came.
    changes = () => json({ detail: 'session not found' }, 409)
    render(<ChangesView session={row()} />)
    expect(await screen.findByText('session not found')).toBeInTheDocument()
  })

  it('draws the first 2000 lines of a long diff, then all of them on request', async () => {
    const body = Array.from({ length: 2500 }, (_, i) => `+line ${i + 1}`)
    diff = (path) => json({ path, text: ['@@ -0,0 +1,2500 @@', ...body, ''].join('\n'), truncated: false, binary: false })
    render(<ChangesView session={row()} />)
    fireEvent.click(await screen.findByRole('button', { name: /src\/lib\/drafts\.ts/ }))
    expect(await screen.findByText('line 2000')).toBeInTheDocument()
    expect(screen.queryByText('line 2001')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Show all 2500 lines' }))
    expect(screen.getByText('line 2500')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /Show all/ })).toBeNull()
  })

  it('keeps the line numbers from a reader', async () => {
    render(<ChangesView session={row()} />)
    fireEvent.click(await screen.findByRole('button', { name: /src\/lib\/drafts\.ts/ }))
    const line = (await screen.findByText('const MAX = 8192')).parentElement!
    const numbers = [...line.querySelectorAll('.num')]
    expect(numbers).toHaveLength(2)
    for (const n of numbers) expect(n).toHaveAttribute('aria-hidden', 'true')
  })
})
