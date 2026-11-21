import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import { WatchdogSection } from './WatchdogSection'

const machine = { id: 4, name: 'studio' }
const status = {
  heartbeat: { at: new Date().toISOString(), age_seconds: 4, version: 'v0.1.0', pid: 11, state: {} },
  commands: [], events: [], pending_ttl_seconds: 600,
}

function reply(body: unknown, status_ = 200) {
  return new Response(JSON.stringify(body), { status: status_ })
}

function stub() {
  const fetchMock = vi.fn().mockImplementation(async (_url: string, init?: RequestInit) =>
    init?.method === 'POST' ? reply({ created: true }, 201) : reply(status))
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

const posts = (m: ReturnType<typeof vi.fn>) => m.mock.calls.filter(([, init]) => init?.method === 'POST')

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('WatchdogSection', () => {
  it('update needs a tag', async () => {
    const fetchMock = stub()
    render(<WatchdogSection machine={machine} />)
    await screen.findByText('v0.1.0')
    const update = screen.getByRole('button', { name: 'Update' })
    expect(update).toBeDisabled()
    fireEvent.change(screen.getByLabelText(/Tag/), { target: { value: 'main' } })
    expect(update).toBeDisabled()
    fireEvent.change(screen.getByLabelText(/Tag/), { target: { value: 'v0.2.0' } })
    expect(update).toBeEnabled()
    fireEvent.click(update)
    await waitFor(() => expect(posts(fetchMock)).toHaveLength(1))
    expect(posts(fetchMock)[0][0]).toBe('/_api/machines/4/watchdog/update')
    expect(JSON.parse(posts(fetchMock)[0][1].body)).toEqual({ tag: 'v0.2.0' })
  })

  it('restart waits for the confirm', async () => {
    const fetchMock = stub()
    render(<WatchdogSection machine={machine} />)
    await screen.findByText('v0.1.0')
    fireEvent.click(screen.getByRole('button', { name: 'Restart' }))
    expect(posts(fetchMock)).toHaveLength(0)
    fireEvent.click(screen.getByRole('button', { name: 'Restart watchdog' }))
    await waitFor(() => expect(posts(fetchMock)).toHaveLength(1))
    expect(posts(fetchMock)[0][0]).toBe('/_api/machines/4/watchdog/restart')
  })
})
