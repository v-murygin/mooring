import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'
import { MemoryRouter, Route, Routes, useLocation } from 'react-router-dom'

import { HistoryTab } from './HistoryTab'

const ID = '5f0c3a52-8e2b-4c1d-9a7e-1b2c3d4e5f60'

function reply(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status })
}

function stub(answer: () => Response) {
  const fetchMock = vi.fn().mockImplementation(async () => answer())
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

function Where() {
  const location = useLocation()
  return <p>at {location.pathname}{location.search}</p>
}

function renderTab(offAgents: string[] = []) {
  return render(
    <MemoryRouter initialEntries={['/machines']}>
      <Routes>
        <Route path="/machines" element={<HistoryTab machineId={1} offAgents={offAgents} />} />
        <Route path="/new" element={<Where />} />
      </Routes>
    </MemoryRouter>,
  )
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('HistoryTab', () => {
  it('history continue prefills the form', async () => {
    const fetchMock = stub(() => reply({
      items: [
        { agent: 'claude', agent_session_id: ID, cwd: '/work/video production', title: 'Cut the trailer',
          last_at: new Date(Date.now() - 5 * 60_000).toISOString() },
        { agent: 'codex', agent_session_id: 'b', cwd: null, title: null, last_at: null },
        { agent: 'codex', agent_session_id: 'c', cwd: '/work/b', title: 'Codex one', last_at: null, account: 2 },
        // a row that names no agent cannot be resumed: it would start the wrong one
        { agent_session_id: 'd', cwd: '/work/c', title: 'No agent', last_at: null },
      ],
    }))
    renderTab()
    expect(await screen.findByText('Cut the trailer')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledOnce()
    expect(fetchMock.mock.calls[0][0]).toBe('/_api/machines/1/history')
    expect(screen.getByText('/work/video production')).toBeInTheDocument()
    expect(screen.getByText('Untitled')).toBeInTheDocument()
    // A conversation with no folder cannot be resumed from here: no button, a reason.
    const buttons = screen.getAllByRole('button', { name: /^Continue/ })
    expect(buttons.map((b) => b.getAttribute('aria-label'))).toEqual(['Continue Cut the trailer', 'Continue Codex one'])
    expect(screen.getByText('No folder recorded')).toBeInTheDocument()
    fireEvent.click(buttons[0])
    expect(await screen.findByText(
      `at /new?machine=1&cwd=%2Fwork%2Fvideo%20production&agent=claude&resume_from=${ID}`)).toBeInTheDocument()
  })

  it("a Codex row's account goes on the resume link", async () => {
    stub(() => reply({
      items: [{ agent: 'codex', agent_session_id: 'c', cwd: '/work/b', title: 'Codex one', last_at: null, account: 2 }],
    }))
    renderTab()
    fireEvent.click(await screen.findByRole('button', { name: 'Continue Codex one' }))
    expect(await screen.findByText('at /new?machine=1&cwd=%2Fwork%2Fb&agent=codex&resume_from=c&account=2'))
      .toBeInTheDocument()
  })

  it("an off agent's conversation continues in another agent, carried over", async () => {
    stub(() => reply({
      items: [{ agent: 'codex', agent_session_id: 'c', cwd: '/work/b', title: 'Codex one', last_at: null, account: 2 }],
    }))
    renderTab(['codex'])
    fireEvent.click(await screen.findByRole('button', { name: 'Continue Codex one' }))
    expect(await screen.findByText('at /new?machine=1&cwd=%2Fwork%2Fb&carry_agent=codex&carry_from=c&carry_account=2'))
      .toBeInTheDocument()
  })

  it('an offline machine shows Machine offline', async () => {
    stub(() => reply({ detail: 'machine offline' }, 503))
    renderTab()
    expect(await screen.findByText('Machine offline')).toBeInTheDocument()
  })

  it('a silent machine says it did not answer', async () => {
    const fetchMock = stub(() => reply({ detail: 'machine unreachable' }, 504))
    renderTab()
    expect(await screen.findByText('Machine did not answer - try again')).toBeInTheDocument()
    fetchMock.mockImplementation(async () => reply({ items: [] }))
    fireEvent.click(screen.getByRole('button', { name: 'Try again' }))
    expect(await screen.findByText('No conversations yet')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledTimes(2)
  })

  it('an empty list says so', async () => {
    stub(() => reply({ items: [] }))
    renderTab()
    expect(await screen.findByText('No conversations yet')).toBeInTheDocument()
  })
})
