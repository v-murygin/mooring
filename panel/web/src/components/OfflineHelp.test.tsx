import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import type { Machine } from '@/api/machines'
import { OfflineHelp } from './OfflineHelp'

const machine = {
  id: 4, name: 'studio', online: false, last_seen_at: new Date(Date.now() - 300_000).toISOString(), has_watchdog: true,
} as Machine

const status = {
  heartbeat: { at: new Date().toISOString(), age_seconds: 4, version: '0.4.0', pid: 1, state: { agent: { crashloop: false } } },
  commands: [],
}

function stub(body: unknown = status) {
  const fetchMock = vi.fn().mockImplementation(async (_url: string, init?: RequestInit) =>
    new Response(JSON.stringify(init?.method === 'POST' ? { created: true } : body), { status: init?.method === 'POST' ? 201 : 200 }))
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}
const posts = (m: ReturnType<typeof vi.fn>) => m.mock.calls.filter(([, init]) => init?.method === 'POST')

let writeText: ReturnType<typeof vi.fn>
beforeEach(() => {
  writeText = vi.fn().mockResolvedValue(undefined)
  Object.defineProperty(navigator, 'clipboard', { configurable: true, value: { writeText } })
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('OfflineHelp', () => {
  it('inline: the title once, and the copy buttons carry the exact commands', async () => {
    stub()
    render(<OfflineHelp machine={machine} variant="inline" />)
    expect(screen.getAllByText(/studio is offline/)).toHaveLength(1)
    fireEvent.click(screen.getAllByRole('button', { name: 'copy command' })[0])
    expect(writeText).toHaveBeenLastCalledWith('launchctl print gui/$(id -u)/com.murygin.workflow-murygin.agent')
    fireEvent.click(screen.getAllByRole('button', { name: /copy command|copied/ })[1])
    expect(writeText).toHaveBeenLastCalledWith('tail -n 50 ~/.local/state/workflow-murygin/agent.log')
  })

  it('Restart asks to confirm, then posts', async () => {
    const fetchMock = stub()
    render(<OfflineHelp machine={machine} variant="inline" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Restart the agent' }))
    expect(posts(fetchMock)).toHaveLength(0)
    fireEvent.click(screen.getByRole('button', { name: 'Restart watchdog' }))
    await waitFor(() => expect(posts(fetchMock)).toHaveLength(1))
    expect(posts(fetchMock)[0][0]).toBe('/_api/machines/4/watchdog/restart')
  })

  it('the crash-loop fuse offers Start', async () => {
    const fetchMock = stub({ ...status, heartbeat: { ...status.heartbeat, state: { agent: { crashloop: true } } } })
    render(<OfflineHelp machine={machine} variant="inline" />)
    fireEvent.click(await screen.findByRole('button', { name: 'Start' }))
    fireEvent.click(screen.getByRole('button', { name: 'Start watchdog' }))
    await waitFor(() => expect(posts(fetchMock)).toHaveLength(1))
    expect(posts(fetchMock)[0][0]).toBe('/_api/machines/4/watchdog/start')
  })

  it('a machine without a watchdog never asks core for one', () => {
    const fetchMock = stub()
    render(<OfflineHelp machine={{ ...machine, has_watchdog: false }} variant="inline" />)
    expect(fetchMock).not.toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: /Restart|Start/ })).toBeNull()
  })

  it('sheet: a What to check button opens the same help', async () => {
    stub()
    render(<OfflineHelp machine={machine} variant="sheet" />)
    expect(screen.queryByText(/Asleep or lid closed/)).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'What to check' }))
    expect(await screen.findByText(/Asleep or lid closed/)).toBeInTheDocument()
    expect(screen.getAllByRole('button', { name: 'copy command' })).toHaveLength(2)
  })

  it('sheet: closing it puts focus back on What to check', async () => {
    stub()
    render(<OfflineHelp machine={machine} variant="sheet" />)
    const trigger = screen.getByRole('button', { name: 'What to check' })
    trigger.focus()
    fireEvent.click(trigger)
    const sheet = await screen.findByRole('dialog')
    fireEvent.keyDown(sheet, { key: 'Escape' })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    await waitFor(() => expect(document.activeElement).toBe(trigger))
  })
})
