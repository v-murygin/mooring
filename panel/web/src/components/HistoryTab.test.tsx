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

function renderTab() {
  return render(
    <MemoryRouter initialEntries={['/machines']}>
      <Routes>
        <Route path="/machines" element={<HistoryTab machineId={1} />} />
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
        { claude_session_id: ID, cwd: '/work/video production', title: 'Cut the trailer',
          last_at: new Date(Date.now() - 5 * 60_000).toISOString() },
        { claude_session_id: 'b', cwd: null, title: null, last_at: null },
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
    expect(buttons).toHaveLength(1)
    expect(buttons[0]).toHaveAccessibleName('Continue Cut the trailer')
    expect(screen.getByText('No folder recorded')).toBeInTheDocument()
    fireEvent.click(buttons[0])
    expect(await screen.findByText(
      `at /new?machine=1&cwd=%2Fwork%2Fvideo%20production&resume_from=${ID}`)).toBeInTheDocument()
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
