import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import { NewSession } from './NewSession'

const accounts = [
  { agent: 'claude', id: 1, label: 'a@x', active: true, signed_in: true, usage: null },
  { agent: 'claude', id: 2, label: 'work', active: false, signed_in: true, usage: null },
  { agent: 'codex', id: 1, label: 'me@example.com', active: true, signed_in: true, usage: null },
  { agent: 'codex', id: 2, label: 'Codex 2', active: false, signed_in: false, usage: null },
]
const EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max']
const CLAUDE_CAPS = {
  live_mode: true, live_model: true, live_effort: false, questions: true, plan_mode: true, resume: true,
  fork: true, fork_at: true, chosen_session_id: true, gates_commands: true, usage_windows: true,
  slash_commands: true, continue_on_mac: true,
}
const claude = {
  agent: 'claude', version: '2.1.0', signed_in: true, default_model: 'opus',
  models: [
    { value: 'opus', label: 'Opus', efforts: EFFORTS },
    { value: 'sonnet', label: 'Sonnet', efforts: EFFORTS },
    { value: 'haiku', label: 'Haiku', efforts: [] },
  ],
  modes: ['ask', 'auto_edit', 'plan', 'auto', 'allowed_only', 'full'],
  capabilities: CLAUDE_CAPS,
}
const codex = {
  agent: 'codex', version: '0.151.0', signed_in: true, default_model: 'gpt-5.5-codex',
  models: [
    { value: 'gpt-5.5-codex', label: 'GPT-5.5 Codex', efforts: ['low', 'medium', 'high'] },
    { value: 'gpt-5.5-mini', label: 'GPT-5.5 Mini', efforts: [] },
  ],
  modes: ['ask', 'auto_edit', 'allowed_only', 'full'],
  capabilities: { ...CLAUDE_CAPS, live_effort: true, plan_mode: false, fork_at: false, chosen_session_id: false },
}
const agents: Record<string, unknown>[] = [claude, codex]
const machines = [
  { id: 3, name: 'old', online: false, accounts: null, agents: null, recent_folders: [], non_ended_sessions: 0 },
  { id: 4, name: 'studio', online: true, accounts, agents, recent_folders: ['/work/a', '/work/b'], non_ended_sessions: 3 },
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

/** A recent folder's row, unfolding the recent folders first when it is folded away. */
async function folder(path: string): Promise<HTMLElement> {
  const shown = screen.queryByRole('button', { name: path })
  if (shown) return shown
  fireEvent.click(await screen.findByRole('button', { name: /recent folders/i }))
  return screen.findByRole('button', { name: path })
}

async function pick(label: string, option: string | RegExp) {
  fireEvent.keyDown(screen.getByLabelText(label), { key: 'ArrowDown' })
  const listbox = await screen.findByRole('listbox')
  fireEvent.click(within(listbox).getByRole('option', { name: option }))
  await waitFor(() => expect(screen.queryByRole('listbox')).toBeNull())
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
  it('folds the recent folders to the picked one, with Browse below', async () => {
    stub()
    renderAt('/new?machine=4')
    const unfold = await screen.findByRole('button', { name: 'Recent folders' })
    expect(screen.queryByRole('button', { name: '/work/a' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Browse' })).toBeInTheDocument()
    fireEvent.click(unfold)
    expect(unfold).toHaveAttribute('aria-expanded', 'true')
    fireEvent.click(screen.getByRole('button', { name: '/work/a' }))
    // picked: only that folder shows, the others fold behind one row
    expect(screen.getByRole('button', { name: '/work/a' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.queryByRole('button', { name: '/work/b' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Other recent folders' }))
    expect(screen.getByRole('button', { name: '/work/b' })).toBeInTheDocument()
  })

  it('new session remembers options per folder', async () => {
    localStorage.setItem('wm-new-session:4:/work/a',
      JSON.stringify({ model: 'sonnet', effort: 'low', permission_mode: 'plan' }))
    const fetchMock = stub()
    renderAt('/new?machine=4')
    fireEvent.click(await folder('/work/b'))
    expect(screen.getByLabelText('Model')).toHaveTextContent(/opus/i)
    expect(screen.getByLabelText('Effort')).toHaveTextContent('high')
    expect(screen.getByLabelText('Permission mode')).toHaveTextContent('Auto')
    fireEvent.click(await folder('/work/a'))
    expect(screen.getByLabelText('Model')).toHaveTextContent(/sonnet/i)
    expect(screen.getByLabelText('Effort')).toHaveTextContent('low')
    expect(screen.getByLabelText('Permission mode')).toHaveTextContent('Plan')

    fireEvent.click(await folder('/work/b'))
    fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
    await screen.findByText('session page')
    expect(created(fetchMock)).toMatchObject({ cwd: '/work/b', model: 'opus', effort: 'high', permission_mode: 'auto' })
    expect(JSON.parse(localStorage.getItem('wm-new-session:4:/work/b')!)).toEqual(
      { agent: 'claude', model: 'opus', effort: 'high', permission_mode: 'auto' })
  })

  it("offers Tether's permission modes, with their labels, and starts with the value", async () => {
    const fetchMock = stub()
    renderAt('/new?machine=4')
    fireEvent.click(await folder('/work/b'))
    fireEvent.keyDown(screen.getByLabelText('Permission mode'), { key: 'ArrowDown' })
    const listbox = await screen.findByRole('listbox')
    expect(within(listbox).getAllByRole('option').map((o) => o.textContent))
      .toEqual(['Ask', 'Auto edit', 'Plan', 'Auto', 'Allowed only', 'Full access'])
    fireEvent.click(within(listbox).getByRole('option', { name: 'Allowed only' }))
    await waitFor(() => expect(screen.queryByRole('listbox')).toBeNull())
    expect(screen.getByLabelText('Permission mode')).toHaveTextContent('Allowed only')
    fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
    await screen.findByText('session page')
    expect(created(fetchMock)).toMatchObject({ permission_mode: 'allowed_only' })
  })

  it('picking Codex offers its models, modes and accounts, and starts a Codex session', async () => {
    const fetchMock = stub()
    renderAt('/new?machine=4')
    fireEvent.click(await folder('/work/a'))
    fireEvent.click(screen.getByRole('radio', { name: 'Codex' }))
    expect(screen.getByRole('radio', { name: 'Codex' })).toHaveAttribute('aria-checked', 'true')
    expect(screen.getByLabelText('Model')).toHaveTextContent('GPT-5.5 Codex')
    expect(screen.getByLabelText('Effort')).toHaveTextContent('high')
    expect(screen.getByLabelText('Permission mode')).toHaveTextContent('Ask')
    expect(screen.getByLabelText('Account')).toHaveTextContent("The Mac's active account (#1)")
    expect(screen.queryByText(/runs shell commands without asking/)).toBeNull()

    fireEvent.keyDown(screen.getByLabelText('Permission mode'), { key: 'ArrowDown' })
    let listbox = await screen.findByRole('listbox')
    expect(within(listbox).getAllByRole('option').map((o) => o.textContent))
      .toEqual(['Ask', 'Auto edit', 'Allowed only', 'Full access'])
    fireEvent.click(within(listbox).getByRole('option', { name: 'Auto edit' }))
    await waitFor(() => expect(screen.queryByRole('listbox')).toBeNull())

    fireEvent.keyDown(screen.getByLabelText('Model'), { key: 'ArrowDown' })
    listbox = await screen.findByRole('listbox')
    expect(within(listbox).getAllByRole('option').map((o) => o.textContent)).toEqual(['GPT-5.5 Codex', 'GPT-5.5 Mini'])
    fireEvent.click(within(listbox).getByRole('option', { name: 'GPT-5.5 Codex' }))
    await waitFor(() => expect(screen.queryByRole('listbox')).toBeNull())

    fireEvent.keyDown(screen.getByLabelText('Account'), { key: 'ArrowDown' })
    listbox = await screen.findByRole('listbox')
    expect(within(listbox).getAllByRole('option').map((o) => o.textContent)).toEqual([
      "The Mac's active account (#1)", 'Pin to #1 - me@example.com', 'Pin to #2 - Codex 2 (signed out)',
    ])
    // A signed-out account cannot be pinned.
    expect(within(listbox).getByRole('option', { name: /#2 - Codex 2/ })).toHaveAttribute('aria-disabled', 'true')
    fireEvent.click(within(listbox).getByRole('option', { name: 'Pin to #1 - me@example.com' }))
    await waitFor(() => expect(screen.queryByRole('listbox')).toBeNull())

    fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
    await screen.findByText('session page')
    const body = created(fetchMock)
    expect(body).toEqual({
      machine_id: 4, cwd: '/work/a', agent: 'codex', model: 'gpt-5.5-codex', effort: 'high',
      permission_mode: 'auto_edit', account: 1,
    })
    expect(body).not.toHaveProperty('agent_session_id')
  })

  it("a Claude pin and Plan mode do not follow a trip through Codex back to Claude", async () => {
    const fetchMock = stub()
    renderAt('/new?machine=4')
    fireEvent.click(await folder('/work/a'))
    await pick('Account', 'Pin to #2 - work')
    await pick('Permission mode', 'Plan')
    fireEvent.click(screen.getByRole('radio', { name: 'Codex' }))
    expect(screen.getByLabelText('Account')).toHaveTextContent("The Mac's active account (#1)")
    expect(screen.getByLabelText('Permission mode')).toHaveTextContent('Ask')
    fireEvent.click(screen.getByRole('radio', { name: 'Claude' }))
    expect(screen.getByLabelText('Account')).toHaveTextContent("The Mac's active account (#1)")
    expect(screen.getByLabelText('Permission mode')).toHaveTextContent('Auto')
    fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
    await screen.findByText('session page')
    const body = created(fetchMock)
    expect(body).toMatchObject({ agent: 'claude', permission_mode: 'auto' })
    expect(body).not.toHaveProperty('account')
  })

  it('a signed-out agent cannot be picked and says where to sign in', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async (url: string) =>
      url === '/_api/machines'
        ? reply({ machines: [{ ...machines[1], agents: [claude, { ...codex, signed_in: false }] }] })
        : reply({}, 404)))
    renderAt('/new?machine=4')
    const radio = await screen.findByRole('radio', { name: 'Codex' })
    expect(radio).toBeDisabled()
    expect(screen.getByText(/Sign in on studio first/)).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'codex login' })).toHaveAttribute('href', '/machines/4/shell')
  })

  it('Hermes offers ask, auto edit and full, with the warning in every mode', async () => {
    const hermes = {
      ...codex, agent: 'hermes', modes: ['ask', 'auto_edit', 'full'],
      capabilities: { ...codex.capabilities, gates_commands: false },
    }
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async (url: string) =>
      url === '/_api/machines' ? reply({ machines: [{ ...machines[1], agents: [claude, hermes] }] }) : reply({}, 404)))
    renderAt('/new?machine=4')
    fireEvent.click(await screen.findByRole('radio', { name: 'Hermes' }))
    expect(screen.getByText('Hermes runs shell commands without asking, in every mode')).toBeInTheDocument()
    fireEvent.click(await folder('/work/a'))
    fireEvent.click(screen.getByRole('radio', { name: 'Hermes' }))
    fireEvent.keyDown(screen.getByLabelText('Permission mode'), { key: 'ArrowDown' })
    const listbox = await screen.findByRole('listbox')
    expect(within(listbox).getAllByRole('option').map((o) => o.textContent)).toEqual(['Ask', 'Auto edit', 'Full access'])
    fireEvent.click(within(listbox).getByRole('option', { name: 'Full access' }))
    await waitFor(() => expect(screen.queryByRole('listbox')).toBeNull())
    expect(screen.getByText('Hermes runs shell commands without asking, in every mode')).toBeInTheDocument()
  })

  it('a one-account agent has no Account row, and its start sends no account', async () => {
    const hermes = { ...codex, agent: 'hermes', modes: ['ask'], capabilities: { ...codex.capabilities, gates_commands: false } }
    const one = [...accounts, { agent: 'hermes', id: 1, label: 'nous', active: true, signed_in: true, usage: null }]
    const fetchMock = vi.fn().mockImplementation(async (url: string, init?: RequestInit) =>
      url === '/_api/machines' ? reply({ machines: [{ ...machines[1], accounts: one, agents: [claude, hermes] }] })
        : url === '/_api/sessions' && init?.method === 'POST' ? reply({ session_id: 42, command_id: 'c' }, 201)
          : reply({}, 404))
    vi.stubGlobal('fetch', fetchMock)
    renderAt('/new?machine=4')
    fireEvent.click(await folder('/work/a'))
    await screen.findByLabelText('Account')
    fireEvent.click(screen.getByRole('radio', { name: 'Hermes' }))
    expect(screen.queryByLabelText('Account')).toBeNull()
    expect(screen.queryByText('Account')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
    await screen.findByText('session page')
    expect(created(fetchMock)).not.toHaveProperty('account')
  })

  it('a remembered mode of the old names is dropped for the default', async () => {
    localStorage.setItem('wm-new-session:4:/work/a',
      JSON.stringify({ model: 'sonnet', effort: 'low', permission_mode: 'acceptEdits' }))
    stub()
    renderAt('/new?machine=4')
    fireEvent.click(await folder('/work/a'))
    expect(screen.getByLabelText('Permission mode')).toHaveTextContent('Auto')
  })

  it('recent folder rows do not overflow: the button text is the full path', async () => {
    const long = '/Users/someone/Development/projects/personal/some-very-long-parent/another-long-folder/some-project'
    const fetchMock = vi.fn().mockImplementation(async (url: string) =>
      url === '/_api/machines'
        ? reply({ machines: [{ ...machines[1], recent_folders: [long] }] })
        : reply({}, 404))
    vi.stubGlobal('fetch', fetchMock)
    renderAt('/new?machine=4')
    const row = await folder(long)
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

  it("runs on the Mac's active account unless pinned, and a pin sends account, never switch_to", async () => {
    const fetchMock = stub()
    renderAt('/new?machine=4')
    const trigger = await screen.findByLabelText('Account')
    expect(trigger).toHaveTextContent("The Mac's active account (#1)")
    expect(screen.queryByText(/does not follow/)).toBeNull()
    fireEvent.keyDown(trigger, { key: 'ArrowDown' })
    const listbox = await screen.findByRole('listbox')
    expect(within(listbox).getAllByRole('option').map((o) => o.textContent)).toEqual([
      "The Mac's active account (#1)", 'Pin to #1 - a@x', 'Pin to #2 - work',
    ])
    fireEvent.click(within(listbox).getByRole('option', { name: 'Pin to #2 - work' }))
    expect(await screen.findByText(
      "A pinned session stays on #2 and does not follow a switch of the Mac's account.")).toBeInTheDocument()
    expect(screen.queryByText(/Switching studio/)).toBeNull()
    fireEvent.click(await folder('/work/a'))
    fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
    await screen.findByText('session page')
    const body = created(fetchMock)
    expect(body.account).toBe(2)
    expect(body).not.toHaveProperty('switch_to')
  })

  it('an unpinned start sends no account', async () => {
    const fetchMock = stub()
    renderAt('/new?machine=4')
    fireEvent.click(await folder('/work/a'))
    fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
    await screen.findByText('session page')
    expect(created(fetchMock)).not.toHaveProperty('account')
  })

  it("offers the Mac's own models by their labels", async () => {
    stub()
    renderAt('/new?machine=4')
    fireEvent.click(await folder('/work/a'))
    fireEvent.keyDown(screen.getByLabelText('Model'), { key: 'ArrowDown' })
    const listbox = await screen.findByRole('listbox')
    expect(within(listbox).getAllByRole('option').map((o) => o.textContent)).toEqual(['Opus', 'Sonnet', 'Haiku'])
  })

  it('a model without efforts hides the effort choice', async () => {
    const fetchMock = stub()
    renderAt('/new?machine=4')
    fireEvent.click(await folder('/work/a'))
    expect(screen.getByLabelText('Effort')).toBeInTheDocument()
    fireEvent.keyDown(screen.getByLabelText('Model'), { key: 'ArrowDown' })
    fireEvent.click(within(await screen.findByRole('listbox')).getByRole('option', { name: 'Haiku' }))
    await waitFor(() => expect(screen.queryByLabelText('Effort')).toBeNull())
    fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
    await screen.findByText('session page')
    expect(created(fetchMock)).toMatchObject({ model: 'haiku' })
  })

  it('a Mac that has not reported its models says so and starts nothing', async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string) =>
      url === '/_api/machines' ? reply({ machines: [{ ...machines[1], agents: null }] }) : reply({}, 404))
    vi.stubGlobal('fetch', fetchMock)
    renderAt('/new?machine=4')
    fireEvent.click(await folder('/work/a'))
    expect(screen.getByText('studio has not reported its models yet - wait for its agent to start')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Start session' })).toBeDisabled()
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

  it("a resume keeps its conversation's agent", async () => {
    const fetchMock = stub()
    renderAt('/new?machine=4&cwd=%2Fwork%2Fa&agent=codex&resume_from=thr_1')
    await screen.findByLabelText('Prompt')
    expect(screen.getAllByRole('radio').map((r) => r.textContent)).toEqual(['Codex'])
    expect(screen.getByLabelText('Model')).toHaveTextContent('GPT-5.5 Codex')
    fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
    await screen.findByText('session page')
    expect(created(fetchMock)).toMatchObject({ agent: 'codex', resume_from: 'thr_1', permission_mode: 'ask' })
  })

  it("a resume of a Codex thread starts on the account the history list names", async () => {
    const fetchMock = stub()
    renderAt('/new?machine=4&cwd=%2Fwork%2Fa&agent=codex&resume_from=thr_1&account=1')
    await screen.findByLabelText('Prompt')
    fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
    await screen.findByText('session page')
    expect(created(fetchMock)).toMatchObject({ agent: 'codex', resume_from: 'thr_1', account: 1 })
  })

  it("an off agent's conversation starts in another agent, carried over", async () => {
    // What the machine's History links to for a conversation of an agent that is off.
    machines[1].agents = [claude, { ...codex, enabled: false }]
    try {
      const fetchMock = stub()
      renderAt('/new?machine=4&cwd=%2Fwork%2Fa&carry_agent=codex&carry_from=thr_1&carry_account=2')
      await screen.findByLabelText('Prompt')
      expect(screen.getByText('Codex is off on studio - continue this conversation in another agent'))
        .toBeInTheDocument()
      expect(screen.getByLabelText('Machine')).toBeDisabled()
      expect(screen.getByRole('radio', { name: 'Codex' })).toBeDisabled()
      expect(screen.getByRole('radio', { name: 'Claude' })).toHaveAttribute('aria-checked', 'true')
      fireEvent.change(screen.getByLabelText('Prompt'), { target: { value: 'go on' } })
      fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
      await screen.findByText('session page')
      const body = created(fetchMock)
      expect(body).toMatchObject({
        machine_id: 4, cwd: '/work/a', agent: 'claude', prompt: 'go on',
        carry_from: { agent: 'codex', conversation: 'thr_1', account: 2 },
      })
      expect(body).not.toHaveProperty('resume_from')
      expect(body).not.toHaveProperty('account')
    } finally {
      machines[1].agents = agents
    }
  })

  it('submit creates and navigates, a refusal shows core detail', async () => {
    const fetchMock = stub()
    renderAt('/new?machine=4')
    fireEvent.click(await folder('/work/a'))
    fireEvent.change(screen.getByLabelText('Prompt'), { target: { value: 'go' } })
    fireEvent.change(screen.getByLabelText(/Title/), { target: { value: 'try' } })
    fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
    await screen.findByText('session page')
    expect(created(fetchMock)).toEqual({
      machine_id: 4, cwd: '/work/a', agent: 'claude', model: 'opus', effort: 'high', permission_mode: 'auto',
      prompt: 'go', title: 'try',
    })
  })

  it('a refusal shows core detail and stays', async () => {
    stub(() => reply({ detail: 'machine has no free slot' }, 409))
    renderAt('/new?machine=4')
    fireEvent.click(await folder('/work/a'))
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
    fireEvent.click(await folder('/work/a'))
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
    fireEvent.click(await folder('/work/a'))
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
        title: 'Release 0.2.1', cwd: '/work/release', agent: 'claude', model: 'sonnet', effort: 'low',
        permission_mode: 'plan', state: 'ended', worktree: null, start_prompt: 'Cut release 0.2.1: bump, tag, deploy.', ...over,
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
        JSON.stringify({ model: 'haiku', effort: 'max', permission_mode: 'full' }))
      const fetchMock = stubDuplicate(source())
      renderAt('/new?duplicate=400')
      await waitFor(() => expect(screen.getByLabelText('Prompt')).toHaveValue('Cut release 0.2.1: bump, tag, deploy.'))
      expect(screen.getByLabelText(/Title/)).toHaveValue('Release 0.2.1 (copy)')
      expect(screen.getByText('/work/release')).toBeInTheDocument()
      expect(screen.getByLabelText('Machine')).toHaveTextContent('studio')
      expect(screen.getByLabelText('Model')).toHaveTextContent('Sonnet')
      expect(screen.getByLabelText('Effort')).toHaveTextContent('low')
      expect(screen.getByLabelText('Permission mode')).toHaveTextContent('Plan')
      expect(screen.getByRole('switch', { name: 'New worktree' })).toHaveAttribute('aria-checked', 'false')
      fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
      await screen.findByText('session page')
      expect(created(fetchMock)).toEqual({
        machine_id: 4, cwd: '/work/release', agent: 'claude', model: 'sonnet', effort: 'low', permission_mode: 'plan',
        prompt: 'Cut release 0.2.1: bump, tag, deploy.', title: 'Release 0.2.1 (copy)',
      })
      expect(JSON.parse(localStorage.getItem('wm.draft.new')!)).toMatchObject({ prompt: 'stale' })
    })

    it('a model the Mac does not offer falls back to its default, an effort the model lacks to high', async () => {
      const fetchMock = stubDuplicate(source({ model: 'sonnet[1m]', effort: 'ultra' }))
      renderAt('/new?duplicate=400')
      await waitFor(() => expect(screen.getByLabelText('Model')).toHaveTextContent('Opus'))
      expect(screen.getByLabelText('Effort')).toHaveTextContent('high')
      fireEvent.click(screen.getByRole('button', { name: 'Start session' }))
      await screen.findByText('session page')
      expect(created(fetchMock)).toMatchObject({ model: 'opus', effort: 'high' })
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
