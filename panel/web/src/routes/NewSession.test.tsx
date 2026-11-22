import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import { NewSession } from './NewSession'

const accounts = {
  active: 1, auto_running: false,
  accounts: [
    { number: 1, email: 'a@x', alias: null, active: true, usage: null, login_expires_at: null },
    { number: 2, email: 'b@x', alias: 'work', active: false, usage: null, login_expires_at: null },
  ],
}
const machines = [
  { id: 3, name: 'old', online: false, accounts: null, recent_folders: [], non_ended_sessions: 0 },
  { id: 4, name: 'studio', online: true, accounts, recent_folders: ['/work/a', '/work/b'], non_ended_sessions: 3 },
]

function reply(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status })
}

function stub(create: () => Response = () => reply({ session_id: 42, command_id: 'c' }, 201)) {
  const fetchMock = vi.fn().mockImplementation(async (url: string, init?: RequestInit) =>
    url === '/_api/machines' ? reply({ machines })
      : url === '/_api/sessions' && init?.method === 'POST' ? create()
        : reply({}, 404))
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function renderAt(url: string) {
  return render(
    <MemoryRouter initialEntries={[url]}>
      <Routes>
        <Route path="/new" element={<NewSession />} />
        <Route path="/sessions/:id" element={<p>session page</p>} />
      </Routes>
    </MemoryRouter>,
  )
}

const created = (m: ReturnType<typeof vi.fn>) =>
  JSON.parse(m.mock.calls.find(([u, i]) => u === '/_api/sessions' && i?.method === 'POST')![1].body)

beforeEach(() => {
  // Radix Select reads these; jsdom has neither.
  Element.prototype.scrollIntoView = () => {}
  Element.prototype.hasPointerCapture = () => false
  Element.prototype.releasePointerCapture = () => {}
  // Node's own `localStorage` global shadows jsdom's and is unusable here.
  const store = new Map<string, string>()
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => { store.set(k, v) },
    removeItem: (k: string) => { store.delete(k) },
    clear: () => store.clear(),
  })
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('NewSession', () => {
  it('new session remembers options per folder', async () => {
    localStorage.setItem('wm-new-session:4:/work/a',
      JSON.stringify({ model: 'sonnet', effort: 'low', permission_mode: 'plan' }))
    const fetchMock = stub()
    renderAt('/new?machine=4')
    fireEvent.click(await screen.findByRole('button', { name: '/work/b' }))
    expect(screen.getByLabelText('Model')).toHaveTextContent(/opus/i)
    expect(screen.getByLabelText('Effort')).toHaveTextContent('high')
    expect(screen.getByLabelText('Permission mode')).toHaveTextContent('auto')
    fireEvent.click(screen.getByRole('button', { name: '/work/a' }))
    expect(screen.getByLabelText('Model')).toHaveTextContent(/sonnet/i)
    expect(screen.getByLabelText('Effort')).toHaveTextContent('low')
    expect(screen.getByLabelText('Permission mode')).toHaveTextContent('plan')

    fireEvent.click(screen.getByRole('button', { name: '/work/b' }))
    fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
    await screen.findByText('session page')
    expect(created(fetchMock)).toMatchObject({ cwd: '/work/b', model: 'opus', effort: 'high', permission_mode: 'auto' })
    expect(JSON.parse(localStorage.getItem('wm-new-session:4:/work/b')!)).toEqual(
      { model: 'opus', effort: 'high', permission_mode: 'auto' })
  })

  it('recent folder rows do not overflow: the button text is the full path', async () => {
    const long = '/Users/someone/Development/projects/personal/some-very-long-parent/another-long-folder/workflow-murygin'
    const fetchMock = vi.fn().mockImplementation(async (url: string) =>
      url === '/_api/machines'
        ? reply({ machines: [{ ...machines[1], recent_folders: [long] }] })
        : reply({}, 404))
    vi.stubGlobal('fetch', fetchMock)
    renderAt('/new?machine=4')
    const row = await screen.findByRole('button', { name: long })
    // Leaf and parent are spans of ONE string: nothing is added, nothing is lost.
    expect(row.textContent).toBe(long)
    expect(row).toHaveAttribute('aria-pressed', 'false')
    // The row can shrink (min-w-0, wraps or truncates) instead of forcing the page wider.
    expect(row.querySelector('.min-w-0')).not.toBeNull()
    expect(row.className).toContain('w-full')
    fireEvent.click(row)
    expect(row).toHaveAttribute('aria-pressed', 'true')
  })

  it('the account select has a visible label, and Start session is the last control', async () => {
    stub()
    renderAt('/new?machine=4')
    await screen.findByLabelText('Account')
    expect(screen.getByText('Account')).toBeVisible()
    const order = [...document.querySelectorAll('form label, form button')]
    expect(order.at(-1)).toHaveTextContent('Start session')
  })

  it('has a way back to Sessions, because a phone hides the tab bar here', async () => {
    // A standalone PWA has no browser back: without this link the screen
    // is a dead end under 768.
    stub()
    renderAt('/new')
    expect(await screen.findByRole('heading', { level: 1, name: 'New session' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Sessions' })).toHaveAttribute('href', '/')
  })

  it('Browse opens the folder picker in a sheet on a phone', async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string) =>
      url === '/_api/machines' ? reply({ machines })
        : url.startsWith('/_api/machines/4/folders') ? reply({ path: '~/Development', entries: [{ name: 'app', git: true }] })
          : reply({}, 404))
    vi.stubGlobal('fetch', fetchMock)
    renderAt('/new?machine=4')
    fireEvent.click(await screen.findByRole('button', { name: 'Browse' }))
    const dialog = await screen.findByRole('dialog', { name: 'Choose a folder' })
    fireEvent.click(await within(dialog).findByRole('button', { name: /app/ }))
    fireEvent.click(within(dialog).getByRole('button', { name: 'Use this folder' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(screen.getByText('~/Development/app')).toBeInTheDocument()
  })

  it('offline machines are disabled and online ones come first', async () => {
    stub()
    renderAt('/new')
    const trigger = await screen.findByLabelText('Machine')
    await waitFor(() => expect(trigger).toHaveTextContent('studio'))
    fireEvent.keyDown(trigger, { key: 'ArrowDown' })
    const options = await screen.findAllByRole('option')
    expect(options.map((o) => o.textContent)).toEqual(['studio', 'old - offline'])
    expect(options[1]).toHaveAttribute('aria-disabled', 'true')
  })

  it('an offline machine shows the offline help', async () => {
    stub()
    renderAt('/new?machine=3')
    expect(await screen.findByText(/old is offline/)).toBeInTheDocument()
    // Said once: the notice is the offline help's body, not beside it.
    expect(screen.getAllByText(/is offline/)).toHaveLength(1)
    expect(screen.getByRole('button', { name: 'Start session' })).toBeDisabled()
  })

  it('switch warning names the count', async () => {
    stub()
    renderAt('/new?machine=4')
    const trigger = await screen.findByLabelText('Account')
    expect(screen.queryByText(/Switching studio/)).toBeNull()
    fireEvent.keyDown(trigger, { key: 'ArrowDown' })
    const listbox = await screen.findByRole('listbox')
    fireEvent.click(within(listbox).getByRole('option', { name: /#2/ }))
    expect(await screen.findByText(/also switches its 3 other running sessions/)).toBeInTheDocument()
  })

  it('prefill from the query', async () => {
    stub()
    renderAt('/new?machine=4&prompt=fix%20the%20build')
    expect(await screen.findByLabelText('Prompt')).toHaveValue('fix the build')
    expect(screen.getByLabelText('Machine')).toHaveTextContent('studio')
  })

  it('resume_from pins machine and folder and is sent', async () => {
    const fetchMock = stub()
    // What the machine's History tab links to.
    renderAt('/new?machine=4&cwd=%2Fwork%2Fvideo%20production&resume_from=abc-123')
    await screen.findByLabelText('Prompt')
    expect(screen.getByText('/work/video production')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'Browse' })).toBeNull()
    expect(screen.queryByRole('button', { name: '/work/a' })).toBeNull()
    expect(screen.getByLabelText('Machine')).toBeDisabled()
    expect(screen.getByLabelText('Machine')).toHaveTextContent('studio')
    // The prompt is optional: the resumed conversation carries on as it was.
    expect(screen.getByLabelText('Prompt')).toHaveValue('')
    fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
    await screen.findByText('session page')
    const body = created(fetchMock)
    expect(body).toMatchObject({ machine_id: 4, cwd: '/work/video production', resume_from: 'abc-123' })
    expect(body).not.toHaveProperty('prompt')
  })

  it('submit creates and navigates, a refusal shows core detail', async () => {
    const fetchMock = stub()
    renderAt('/new?machine=4')
    fireEvent.click(await screen.findByRole('button', { name: '/work/a' }))
    fireEvent.change(screen.getByLabelText('Prompt'), { target: { value: 'go' } })
    fireEvent.change(screen.getByLabelText(/Title/), { target: { value: 'try' } })
    fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
    await screen.findByText('session page')
    expect(created(fetchMock)).toEqual({
      machine_id: 4, cwd: '/work/a', model: 'opus', effort: 'high', permission_mode: 'auto',
      prompt: 'go', title: 'try',
    })
  })

  it('a refusal shows core detail and stays', async () => {
    stub(() => reply({ detail: 'machine has no free slot' }, 409))
    renderAt('/new?machine=4')
    fireEvent.click(await screen.findByRole('button', { name: '/work/a' }))
    fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
    expect(await screen.findByText('machine has no free slot')).toBeInTheDocument()
    expect(screen.queryByText('session page')).toBeNull()
  })

  it('the prompt draft survives a reload and is cleared on start', async () => {
    stub()
    const first = renderAt('/new?machine=4')
    fireEvent.change(await screen.findByLabelText('Prompt'), { target: { value: 'tidy the docs' } })
    fireEvent.change(screen.getByLabelText(/Title/), { target: { value: 'docs' } })
    await waitFor(() => expect(JSON.parse(localStorage.getItem('wm.draft.new')!)).toMatchObject(
      { prompt: 'tidy the docs', title: 'docs' }))
    first.unmount()

    renderAt('/new?machine=4')
    expect(await screen.findByLabelText('Prompt')).toHaveValue('tidy the docs')
    expect(screen.getByLabelText(/Title/)).toHaveValue('docs')
    fireEvent.click(screen.getByRole('button', { name: '/work/a' }))
    fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
    await screen.findByText('session page')
    expect(localStorage.getItem('wm.draft.new')).toBeNull()
    cleanup()

    // A prompt in the URL wins over a draft, and a resume never takes one.
    localStorage.setItem('wm.draft.new', JSON.stringify({ prompt: 'stale', title: 'old', at: Date.now() }))
    renderAt('/new?machine=4&prompt=from%20the%20link')
    expect(await screen.findByLabelText('Prompt')).toHaveValue('from the link')
    cleanup()
    renderAt('/new?machine=4&cwd=%2Fwork%2Fa&resume_from=abc-123')
    expect(await screen.findByLabelText('Prompt')).toHaveValue('')
  })

  it('a draft typed and left within the 400 ms is kept', async () => {
    stub()
    const view = renderAt('/new?machine=4')
    fireEvent.change(await screen.findByLabelText('Prompt'), { target: { value: 'quick thought' } })
    view.unmount()
    expect(JSON.parse(localStorage.getItem('wm.draft.new')!)).toMatchObject({ prompt: 'quick thought', title: '' })
  })

  it('New worktree sends worktree: true', async () => {
    const fetchMock = stub()
    renderAt('/new?machine=4')
    fireEvent.click(await screen.findByRole('button', { name: '/work/a' }))
    const sw = screen.getByRole('switch', { name: 'New worktree' })
    expect(sw).toHaveAttribute('aria-checked', 'false')
    expect(sw).toHaveAccessibleDescription("A new branch wm/cs-N in the repo's .claude/worktrees/, from the last commit")
    fireEvent.click(sw)
    fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
    await screen.findByText('session page')
    expect(created(fetchMock)).toMatchObject({ machine_id: 4, cwd: '/work/a', worktree: true })
  })

  describe('a duplicate', () => {
    const source = (over: Record<string, unknown> = {}) => ({
      session: {
        id: 400, machine_id: 4, machine_name: 'studio', online: true, origin: 'platform',
        title: 'Release 0.2.1', cwd: '/work/release', model: 'sonnet', effort: 'low', permission_mode: 'plan',
        state: 'ended', worktree: null, start_prompt: 'Cut release 0.2.1: bump, tag, deploy.', ...over,
      },
      events: [], answer: { buttons: [], reason: null },
    })
    function stubDuplicate(detail: unknown) {
      const fetchMock = vi.fn().mockImplementation(async (url: string, init?: RequestInit) =>
        url === '/_api/machines' ? reply({ machines })
          : url === '/_api/sessions/400' ? reply(detail)
            : url === '/_api/sessions' && init?.method === 'POST' ? reply({ session_id: 42, command_id: 'c' }, 201)
              : reply({}, 404))
      vi.stubGlobal('fetch', fetchMock)
      return fetchMock
    }

    it('prefills the prompt and folder', async () => {
      // An unrelated draft is not put in its box, nor cleared by its start.
      localStorage.setItem('wm.draft.new', JSON.stringify({ prompt: 'stale', title: 'old', at: Date.now() }))
      // The folder's remembered options do not overwrite the source's.
      localStorage.setItem('wm-new-session:4:/work/release',
        JSON.stringify({ model: 'haiku', effort: 'max', permission_mode: 'manual' }))
      const fetchMock = stubDuplicate(source())
      renderAt('/new?duplicate=400')
      await waitFor(() => expect(screen.getByLabelText('Prompt')).toHaveValue('Cut release 0.2.1: bump, tag, deploy.'))
      expect(screen.getByLabelText(/Title/)).toHaveValue('Release 0.2.1 (copy)')
      expect(screen.getByText('/work/release')).toBeInTheDocument()
      expect(screen.getByLabelText('Machine')).toHaveTextContent('studio')
      expect(screen.getByLabelText('Model')).toHaveTextContent('sonnet')
      expect(screen.getByLabelText('Effort')).toHaveTextContent('low')
      expect(screen.getByLabelText('Permission mode')).toHaveTextContent('plan')
      expect(screen.getByRole('switch', { name: 'New worktree' })).toHaveAttribute('aria-checked', 'false')
      fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
      await screen.findByText('session page')
      expect(created(fetchMock)).toEqual({
        machine_id: 4, cwd: '/work/release', model: 'sonnet', effort: 'low', permission_mode: 'plan',
        prompt: 'Cut release 0.2.1: bump, tag, deploy.', title: 'Release 0.2.1 (copy)',
      })
      expect(JSON.parse(localStorage.getItem('wm.draft.new')!)).toMatchObject({ prompt: 'stale' })
    })

    it('shows and keeps a model or effort outside the lists', async () => {
      const fetchMock = stubDuplicate(source({ model: 'sonnet[1m]', effort: 'ultra' }))
      renderAt('/new?duplicate=400')
      await waitFor(() => expect(screen.getByLabelText('Model')).toHaveTextContent('sonnet[1m]'))
      expect(screen.getByLabelText('Effort')).toHaveTextContent('ultra')
      fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
      await screen.findByText('session page')
      expect(created(fetchMock)).toMatchObject({ model: 'sonnet[1m]', effort: 'ultra' })
    })

    it('of a worktree session starts a new worktree of the same repo', async () => {
      const fetchMock = stubDuplicate(source({
        title: null, cwd: '/work/release/.claude/worktrees/cs-400', start_prompt: null,
        worktree: { path: '/work/release/.claude/worktrees/cs-400', branch: 'wm/cs-400', repo: '/work/release' },
      }))
      renderAt('/new?duplicate=400')
      await waitFor(() => expect(screen.getByLabelText(/Title/)).toHaveValue('cs-400 (copy)'))
      expect(screen.getByLabelText('Prompt')).toHaveValue('')
      expect(screen.getByText('/work/release')).toBeInTheDocument()
      expect(screen.getByRole('switch', { name: 'New worktree' })).toHaveAttribute('aria-checked', 'true')
      fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
      await screen.findByText('session page')
      expect(created(fetchMock)).toMatchObject({ cwd: '/work/release', worktree: true })
    })

    it("says core's refusal when the source cannot be read", async () => {
      vi.stubGlobal('fetch', vi.fn().mockImplementation(async (url: string) =>
        url === '/_api/machines' ? reply({ machines }) : reply({ detail: 'not found' }, 404)))
      renderAt('/new?duplicate=400')
      expect(await screen.findByText('not found')).toBeInTheDocument()
      // The form is still there to fill by hand.
      expect(screen.getByLabelText('Prompt')).toHaveValue('')
    })
  })
})
