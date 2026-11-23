import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

import { JoinRequests } from './JoinRequests'

const ID = '0b6e1f5e-5d1c-4f55-9d1e-3f9a8c7b2a10'
const ID2 = '1c7f2a6f-6e2d-4a66-8e2f-4a0b9d8c3b21'

const soon = () => new Date(Date.now() + 8 * 60_000 - 5_000).toISOString()
const request = (over: Record<string, unknown> = {}) => ({
  id: ID, name: 'MacBook', hostname: 'MacBook-Pro.local', agent_version: '0.6.0',
  fingerprint: 'BRW6-K5HH', created_at: new Date().toISOString(), expires_at: soon(), ...over,
})

function reply(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status })
}

function stub(requests: unknown[], handler?: (url: string, init?: RequestInit) => Response | Promise<Response> | undefined) {
  const fetchMock = vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
    const custom = handler?.(url, init)
    if (custom) return custom
    if (url === '/_api/join-requests') return reply({ requests })
    return reply({ ok: true })
  })
  vi.stubGlobal('fetch', fetchMock)
  return fetchMock
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('JoinRequests', () => {
  it('rows show the name, code, host, agent and minutes left', async () => {
    stub([request()])
    render(<JoinRequests onChanged={() => {}} />)
    const group = await screen.findByRole('region', { name: 'Waiting to connect' })
    expect(within(group).getByText('MacBook')).toBeInTheDocument()
    expect(group).toHaveTextContent('New Mac MacBook wants to connect')
    expect(group).toHaveTextContent('Code BRW6-K5HH · MacBook-Pro.local · agent 0.6.0 · ends in 8 min')
    expect(within(group).getByText('BRW6-K5HH')).toHaveClass('machine')
    expect(within(group).getByRole('button', { name: 'Approve' })).toBeInTheDocument()
    expect(within(group).getByRole('button', { name: 'Deny' })).toBeInTheDocument()
  })

  it('two rows with one name show the warning', async () => {
    stub([request(), request({ id: ID2, fingerprint: 'AAAA-BBBB' })])
    render(<JoinRequests onChanged={() => {}} />)
    expect(await screen.findByText(
      'Two Macs ask to connect as MacBook. Compare the codes before you approve.')).toBeInTheDocument()
  })

  it('one request shows no warning', async () => {
    stub([request()])
    render(<JoinRequests onChanged={() => {}} />)
    await screen.findByRole('region', { name: 'Waiting to connect' })
    expect(screen.queryByText(/Compare the codes/)).toBeNull()
  })

  it('Approve opens the dialog with the name prefilled and edited', async () => {
    const fetchMock = stub([request()])
    const onChanged = vi.fn()
    render(<JoinRequests onChanged={onChanged} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }))
    const dialog = await screen.findByRole('dialog', { name: 'Connect MacBook?' })
    expect(dialog).toHaveTextContent(
      'Approve only if the Mac shows BRW6-K5HH. The Mac then gets its own token; it is never shown here.')
    const name = within(dialog).getByLabelText('Name')
    expect(name).toHaveValue('MacBook')
    fireEvent.change(name, { target: { value: 'Studio' } })
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approve' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
    const post = fetchMock.mock.calls.find(([, i]) => i?.method === 'POST')!
    expect(post[0]).toBe(`/_api/join-requests/${ID}/approve`)
    expect(JSON.parse(post[1].body)).toEqual({ name: 'Studio' })
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
  })

  it('a 409 shows under the field', async () => {
    stub([request()], (_url, init) =>
      init?.method === 'POST'
        ? reply({ detail: 'Another machine already has this name' }, 409) : undefined)
    const onChanged = vi.fn()
    render(<JoinRequests onChanged={onChanged} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approve' }))
    expect(await within(dialog).findByText('Another machine already has this name')).toBeInTheDocument()
    expect(within(dialog).getByLabelText('Name')).toHaveAccessibleDescription(
      'Another machine already has this name')
    expect(onChanged).not.toHaveBeenCalled()
  })

  it('Deny acts at once', async () => {
    const fetchMock = stub([request()])
    const onChanged = vi.fn()
    render(<JoinRequests onChanged={onChanged} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Deny' }))
    await waitFor(() => expect(onChanged).toHaveBeenCalled())
    expect(screen.queryByRole('dialog')).toBeNull()
    const post = fetchMock.mock.calls.find(([, i]) => i?.method === 'POST')!
    expect(post[0]).toBe(`/_api/join-requests/${ID}/deny`)
    expect(post[1].body).toBeUndefined()
  })

  it('the group is hidden with no requests', async () => {
    const fetchMock = stub([])
    render(<JoinRequests onChanged={() => {}} />)
    await waitFor(() => expect(fetchMock).toHaveBeenCalled())
    await waitFor(() => expect(screen.queryByRole('region')).toBeNull())
    expect(screen.queryByText('Waiting to connect')).toBeNull()
  })

  it('the footer reads Approve only if the Mac shows the same code.', async () => {
    stub([request()])
    render(<JoinRequests onChanged={() => {}} />)
    expect(await screen.findByText('Approve only if the Mac shows the same code.')).toBeInTheDocument()
  })

  it('an expired request closes the dialog, says so and drops the row', async () => {
    let listed = [request()]
    stub([], (url, init) => {
      if (url === '/_api/join-requests' && !init?.method) return reply({ requests: listed })
      if (init?.method === 'POST') { listed = []; return reply({ detail: 'This request has ended' }, 404) }
    })
    const onChanged = vi.fn()
    render(<JoinRequests onChanged={onChanged} />)
    fireEvent.click(await screen.findByRole('button', { name: 'Approve' }))
    const dialog = await screen.findByRole('dialog')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Approve' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(await screen.findByText('This request has ended')).toBeInTheDocument()
    expect(screen.queryByText('Waiting to connect')).toBeNull()
    expect(onChanged).toHaveBeenCalled()
  })

  it('a failed list read is shown, not hidden', async () => {
    stub([], (url) => url === '/_api/join-requests' ? reply({ detail: 'core unreachable' }, 502) : undefined)
    render(<JoinRequests onChanged={() => {}} />)
    expect(await screen.findByText('Could not check for Macs waiting to connect')).toBeInTheDocument()
  })

  it('Deny is busy while it runs, so a second press sends nothing', async () => {
    let release = () => {}
    const fetchMock = stub([request()], (_url, init) => {
      if (init?.method !== 'POST') return undefined
      return new Promise<Response>((resolve) => { release = () => resolve(reply({ ok: true })) })
    })
    render(<JoinRequests onChanged={() => {}} />)
    const deny = await screen.findByRole('button', { name: 'Deny' })
    fireEvent.click(deny)
    await waitFor(() => expect(deny).toBeDisabled())
    fireEvent.click(deny)
    expect(fetchMock.mock.calls.filter(([, i]) => i?.method === 'POST')).toHaveLength(1)
    release()
    await waitFor(() => expect(deny).not.toBeDisabled())
  })
})
