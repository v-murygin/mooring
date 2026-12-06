import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import type { SessionRow } from '@/api/sessions'
import type { SessionSocket } from '@/lib/sessionSocket'
import { HandoffDialog } from './HandoffDialog'

function row(over: Partial<SessionRow> = {}): SessionRow {
  return {
    id: 42, machine_id: 2, machine_name: 'studio', online: true, account: 1, origin: 'platform',
    title: 'Fix it', cwd: '/Users/me/app', model: 'opus', effort: 'high', permission_mode: 'auto',
    state: 'idle', display_state: 'idle', needs_input_kind: null, markers: [], agent: 'claude',
    generation: 3, meta: {}, created_at: '2026-11-20T10:00:00Z', last_activity_at: null,
    ended_at: null, end_reason: null, tmux_name: 'cs-42', capabilities: { resume: true }, ...over,
  }
}

const json = (body: unknown, status = 200) => new Response(JSON.stringify(body), { status })
const fetchMock = vi.fn()
const handoffs = () =>
  fetchMock.mock.calls.filter(([u, i]) => i?.method === 'POST' && String(u) === '/_api/sessions/42/handoff')

/** Records the order of the socket's interrupt and the handoff post. */
const order: string[] = []
function socketWith(interrupt: () => Promise<{ ok: boolean; reason?: string }>): SessionSocket {
  return { interrupt: vi.fn(async () => { order.push('interrupt'); return interrupt() }) } as unknown as SessionSocket
}

const inTurn = { state: 'running' as const, display_state: 'running' }

beforeEach(() => {
  order.length = 0
  fetchMock.mockReset().mockImplementation(async (url: string) => {
    if (String(url).endsWith('/handoff')) order.push('handoff')
    return json({ command_id: 'c1' })
  })
  vi.stubGlobal('fetch', fetchMock)
})
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('HandoffDialog', () => {
  it('idle posts once', async () => {
    const onSent = vi.fn()
    render(<HandoffDialog session={row()} socket={socketWith(async () => ({ ok: true }))} onCancel={() => {}} onSent={onSent} />)
    expect(screen.getByRole('dialog', { name: 'Continue on the Mac' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: 'After this turn' })).toBeNull()
    const button = screen.getByRole('button', { name: 'Continue on the Mac' })
    fireEvent.click(button)
    fireEvent.click(button)
    await waitFor(() => expect(onSent).toHaveBeenCalledWith({ command_id: 'c1' }))
    expect(handoffs()).toHaveLength(1)
    expect(JSON.parse(handoffs()[0][1].body)).toEqual({})
  })

  it('interrupt and continue interrupts first', async () => {
    const socket = socketWith(async () => ({ ok: true }))
    const onSent = vi.fn()
    fetchMock.mockImplementation(async () => { order.push('handoff'); return json({ pending: true }) })
    render(<HandoffDialog session={row(inTurn)} socket={socket} onCancel={() => {}} onSent={onSent} />)
    expect(screen.queryByRole('button', { name: 'Continue on the Mac' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Interrupt and continue' }))
    await waitFor(() => expect(onSent).toHaveBeenCalledWith({ pending: true }))
    expect(order).toEqual(['interrupt', 'handoff'])
    expect(handoffs()).toHaveLength(1)
  })

  it('a refused interrupt posts nothing and says why', async () => {
    const socket = socketWith(async () => ({ ok: false, reason: 'offline' }))
    const onSent = vi.fn()
    render(<HandoffDialog session={row(inTurn)} socket={socket} onCancel={() => {}} onSent={onSent} />)
    fireEvent.click(screen.getByRole('button', { name: 'Interrupt and continue' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('offline')
    expect(handoffs()).toHaveLength(0)
    expect(onSent).not.toHaveBeenCalled()
  })

  it('after this turn posts without interrupt', async () => {
    const socket = socketWith(async () => ({ ok: true }))
    const onSent = vi.fn()
    fetchMock.mockImplementation(async () => json({ pending: true }))
    render(<HandoffDialog session={row({ state: 'needs_input', display_state: 'needs_input' })} socket={socket} onCancel={() => {}} onSent={onSent} />)
    fireEvent.click(screen.getByRole('button', { name: 'After this turn' }))
    await waitFor(() => expect(onSent).toHaveBeenCalledWith({ pending: true }))
    expect(socket.interrupt).not.toHaveBeenCalled()
    expect(handoffs()).toHaveLength(1)
  })

  it("says core's refusal in the dialog", async () => {
    fetchMock.mockImplementation(async () => json({ detail: 'The session is stopping' }, 409))
    const onSent = vi.fn()
    render(<HandoffDialog session={row()} socket={null} onCancel={() => {}} onSent={onSent} />)
    fireEvent.click(screen.getByRole('button', { name: 'Continue on the Mac' }))
    expect(await screen.findByRole('alert')).toHaveTextContent('The session is stopping')
    expect(onSent).not.toHaveBeenCalled()
  })

  it('has no interrupt without a socket', () => {
    render(<HandoffDialog session={row(inTurn)} socket={null} onCancel={() => {}} onSent={() => {}} />)
    expect(screen.getByRole('button', { name: 'Interrupt and continue' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'After this turn' })).toBeEnabled()
  })
})
