import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes } from 'react-router-dom'

import type { SessionRow } from '@/api/sessions'
import { ForkDialog } from './ForkDialog'

function row(over: Partial<SessionRow> = {}): SessionRow {
  return {
    id: 12, machine_id: 2, machine_name: 'studio', online: true, account: 1, origin: 'platform',
    title: 'Fix it', cwd: '/Users/me/app', model: 'sonnet', effort: 'low', permission_mode: 'plan',
    state: 'running', display_state: 'running', needs_input_kind: null, markers: [], agent: 'claude',
    generation: 1, meta: {}, created_at: '2026-11-20T10:00:00Z', last_activity_at: null,
    ended_at: null, end_reason: null, tmux_name: 'cs-12', agent_session_id: 'abc', ...over,
  }
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })
const EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max']
const MACHINES = [{
  id: 2, name: 'studio', online: true, accounts: null, recent_folders: [], non_ended_sessions: 1,
  agents: [{
    agent: 'claude', version: '2.1.0', signed_in: true, default_model: 'opus',
    models: [
      { value: 'opus', label: 'Opus', efforts: EFFORTS },
      { value: 'sonnet', label: 'Sonnet', efforts: EFFORTS },
      { value: 'haiku', label: 'Haiku', efforts: [] },
    ],
    modes: ['ask', 'auto_edit', 'plan', 'auto', 'allowed_only', 'full'],
    capabilities: { fork: true, fork_at: true },
  }, {
    agent: 'codex', version: '0.151.0', signed_in: true, default_model: 'gpt-5.5-codex',
    models: [{ value: 'gpt-5.5-codex', label: 'GPT-5.5 Codex', efforts: ['low', 'medium', 'high'] }],
    modes: ['ask', 'auto_edit', 'allowed_only', 'full'],
    capabilities: { fork: true, fork_at: false },
  }],
}]
const fetchMock = vi.fn()
/** Every answer but the machines one, which is always the list above. */
const answering = (create: () => Response) => async (url: string) =>
  (url === '/_api/machines' ? json({ machines: MACHINES }) : create())
const created = () =>
  JSON.parse(fetchMock.mock.calls.find(([u, i]) => u === '/_api/sessions' && i?.method === 'POST')![1].body)

async function renderFork(session: SessionRow, onCancel = () => {}, forkAt?: string) {
  render(
    <MemoryRouter initialEntries={['/sessions/12']}>
      <Routes>
        <Route path="/sessions/12" element={<ForkDialog session={session} forkAt={forkAt} onCancel={onCancel} />} />
        <Route path="/sessions/:id" element={<p>new session page</p>} />
      </Routes>
    </MemoryRouter>,
  )
  // The Mac's models have arrived.
  await screen.findByRole('option', { name: 'Haiku' })
}

beforeEach(() => {
  fetchMock.mockReset().mockImplementation(answering(() => json({ session_id: 77, command_id: 'c' }, 201)))
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('ForkDialog', () => {
  it("a Codex fork offers Codex's models and modes and names no agent: core takes the source's", async () => {
    render(
      <MemoryRouter initialEntries={['/sessions/12']}>
        <Routes>
          <Route path="/sessions/12" element={
            <ForkDialog session={row({ agent: 'codex', model: 'gpt-5.5-codex', effort: 'medium', permission_mode: null })}
              onCancel={() => {}} />} />
          <Route path="/sessions/:id" element={<p>new session page</p>} />
        </Routes>
      </MemoryRouter>,
    )
    await screen.findByRole('option', { name: 'GPT-5.5 Codex' })
    expect(screen.getAllByRole('option', { name: /Ask|Auto edit|Plan|Auto|Allowed only|Full access/ })
      .map((o) => o.textContent)).toEqual(['Ask', 'Auto edit', 'Allowed only', 'Full access'])
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    await screen.findByText('new session page')
    const body = created()
    expect(body).toMatchObject({ fork_from: 12, model: 'gpt-5.5-codex', effort: 'medium', permission_mode: 'ask' })
    expect(body).not.toHaveProperty('agent')
  })

  it('Fork posts fork_from and opens the new session', async () => {
    await renderFork(row())
    const dialog = screen.getByRole('dialog', { name: 'Fork cs-12' })
    expect(dialog).toHaveTextContent(
      'A new session continues a copy of this conversation. The original is not changed.')
    // Preset from the source.
    expect(screen.getByLabelText('Model')).toHaveValue('sonnet')
    expect(screen.getByLabelText('Effort')).toHaveValue('low')
    expect(screen.getByLabelText('Permission mode')).toHaveValue('plan')
    fireEvent.change(screen.getByLabelText('Model'), { target: { value: 'opus' } })
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'try the other way' } })
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    expect(await screen.findByText('new session page')).toBeInTheDocument()
    const body = created()
    expect(body).toMatchObject({
      machine_id: 2, fork_from: 12, model: 'opus', effort: 'low', permission_mode: 'plan',
      prompt: 'try the other way',
    })
    expect(body).not.toHaveProperty('worktree')
    expect(body).not.toHaveProperty('title')
  })

  it("offers the Mac's models by their labels, and a model without efforts hides the effort", async () => {
    await renderFork(row())
    expect(screen.getAllByRole('option').map((o) => o.textContent).slice(0, 3)).toEqual(['Opus', 'Sonnet', 'Haiku'])
    fireEvent.change(screen.getByLabelText('Model'), { target: { value: 'haiku' } })
    expect(screen.queryByLabelText('Effort')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    await screen.findByText('new session page')
    expect(created()).toMatchObject({ model: 'haiku' })
  })

  it("takes the Mac's default model for a source without settings, and no message is sent as none", async () => {
    await renderFork(row({ origin: 'external', model: null, effort: null, permission_mode: null, title: null }))
    expect(screen.getByRole('dialog', { name: 'Fork cs-12' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    await screen.findByText('new session page')
    const body = created()
    expect(body).toMatchObject({ fork_from: 12, model: 'opus', effort: 'high', permission_mode: 'auto' })
    expect(body).not.toHaveProperty('prompt')
  })

  it('New worktree sends worktree: true', async () => {
    await renderFork(row())
    const sw = screen.getByRole('switch', { name: 'New worktree' })
    expect(sw).toHaveAttribute('aria-checked', 'false')
    fireEvent.click(sw)
    expect(sw).toHaveAttribute('aria-checked', 'true')
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    await screen.findByText('new session page')
    expect(created()).toMatchObject({ fork_from: 12, worktree: true })
  })

  it("a refusal says core's text and keeps the dialog", async () => {
    fetchMock.mockImplementation(answering(() =>
      json({ detail: 'studio runs agent 0.3.1; update it to 0.4.0 first' }, 409)))
    const onCancel = vi.fn()
    await renderFork(row(), onCancel)
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    expect(await screen.findByText('studio runs agent 0.3.1; update it to 0.4.0 first')).toBeInTheDocument()
    expect(screen.getByRole('dialog', { name: 'Fork cs-12' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    expect(onCancel).toHaveBeenCalled()
  })

  it('from a chosen message sends fork_at, the uuid alone, beside fork_from', async () => {
    const at = '1b4e28ba-2fa1-41d2-883f-0016d3cca427'
    await renderFork(row(), () => {}, at)
    const dialog = screen.getByRole('dialog', { name: 'Fork cs-12 from this message' })
    expect(dialog).toHaveTextContent(
      'A new session continues a copy of this conversation up to this message and its answer. The original is not changed.')
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    expect(await screen.findByText('new session page')).toBeInTheDocument()
    expect(created()).toEqual({
      machine_id: 2, cwd: '/Users/me/app', fork_from: 12, fork_at: at,
      model: 'sonnet', effort: 'low', permission_mode: 'plan',
    })
  })

  it('a refusal of the agent at the cut says its text and keeps the dialog', async () => {
    fetchMock.mockImplementation(answering(() =>
      json({ detail: 'studio runs agent 0.7.0; update it to 0.8.0 first' }, 409)))
    await renderFork(row(), () => {}, '1b4e28ba-2fa1-41d2-883f-0016d3cca427')
    fireEvent.click(screen.getByRole('button', { name: 'Start' }))
    expect(await screen.findByText('studio runs agent 0.7.0; update it to 0.8.0 first')).toBeInTheDocument()
    expect(screen.getByRole('dialog', { name: 'Fork cs-12 from this message' })).toBeInTheDocument()
  })
})
