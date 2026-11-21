import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import { AccountSelect, AccountSwitch, switchWarning } from './AccountSwitch'

const machine = {
  id: 4,
  name: 'studio',
  non_ended_sessions: 3,
  accounts: {
    active: 1,
    auto_running: false,
    accounts: [
      { number: 1, email: 'a@x', alias: null, active: true, usage: null, login_expires_at: null },
      { number: 2, email: 'b@x', alias: 'work', active: false, usage: null, login_expires_at: null },
    ],
  },
}

function reply(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('AccountSwitch', () => {
  it('switch warning names the machine and the count', () => {
    expect(switchWarning('studio', 2, 3)).toBe(
      'Switching studio to #2 also switches its 3 other running sessions, including ones you started yourself.')
    expect(switchWarning('studio', 2, 0)).toBe('Switching studio to #2.')
  })

  it('confirm calls switchAccount once', async () => {
    const onSwitched = vi.fn()
    const fetchMock = vi.fn().mockImplementation(async (url: string) =>
      url.includes('/commands/')
        ? reply({ command: { id: 'c', type: 'switch_account', status: 'done', detail: null } })
        : reply({ command_id: 'c' }, 201))
    vi.stubGlobal('fetch', fetchMock)
    render(<AccountSwitch machine={machine} onSwitched={onSwitched} />)
    fireEvent.click(screen.getByRole('button', { name: /Switch to #2/ }))
    expect(screen.getByText(/also switches its 3 other running sessions/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Switch' }))
    await waitFor(() => expect(onSwitched).toHaveBeenCalledOnce())
    const posts = fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST')
    expect(posts).toHaveLength(1)
    expect(posts[0][0]).toBe('/_api/machines/4/switch-account')
    expect(JSON.parse(posts[0][1].body)).toEqual({ account: 2 })
  })

  it('rows: every account is a row, the Switch button keeps its long name and the same confirm flow', async () => {
    const withUsage = {
      ...machine,
      accounts: {
        ...machine.accounts,
        accounts: [
          { ...machine.accounts.accounts[0], usage: { fiveHour: { pct: 12 }, sevenDay: { pct: 91 } } },
          machine.accounts.accounts[1],
        ],
      },
    }
    const onSwitched = vi.fn()
    const fetchMock = vi.fn().mockImplementation(async (url: string) =>
      url.includes('/commands/')
        ? reply({ command: { id: 'c', type: 'switch_account', status: 'done', detail: null } })
        : reply({ command_id: 'c' }, 201))
    vi.stubGlobal('fetch', fetchMock)
    render(<AccountSwitch machine={withUsage} onSwitched={onSwitched} rows />)
    expect(screen.getByText('active')).toBeInTheDocument()
    expect(screen.getByText('12%')).toBeInTheDocument()
    expect(screen.getAllByRole('meter')).toHaveLength(2)
    const button = screen.getByRole('button', { name: 'Switch to #2 - work' })
    expect(button).toHaveTextContent(/^Switch$/)
    // Only the non-active account gets a button.
    expect(screen.getAllByRole('button')).toHaveLength(1)
    fireEvent.click(button)
    fireEvent.click(screen.getByRole('button', { name: 'Switch' }))
    await waitFor(() => expect(onSwitched).toHaveBeenCalledOnce())
    expect(fetchMock.mock.calls.filter(([, init]) => init?.method === 'POST')).toHaveLength(1)
  })

  it('AccountSelect has a visible Account label', () => {
    render(<AccountSelect machine={machine} value={1} onChange={() => {}} />)
    expect(screen.getByText('Account')).toBeVisible()
    expect(screen.getByLabelText('Account')).toHaveTextContent('Keep #1')
  })

  it('AccountSelect shows the warning only for another account', () => {
    const { rerender } = render(<AccountSelect machine={machine} value={1} onChange={() => {}} />)
    expect(screen.queryByText(/Switching studio/)).toBeNull()
    expect(screen.getByText('Keep #1')).toBeInTheDocument()
    rerender(<AccountSelect machine={machine} value={2} onChange={() => {}} />)
    expect(screen.getByText(/Switching studio to #2 also switches its 3 other/)).toBeInTheDocument()
  })

  it('an expired switch says the machine is unreachable', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async (url: string) =>
      url.includes('/commands/')
        ? reply({ command: { id: 'c', type: 'switch_account', status: 'expired', detail: null } })
        : reply({ command_id: 'c' }, 201)))
    render(<AccountSwitch machine={machine} />)
    fireEvent.click(screen.getByRole('button', { name: /Switch to #2/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Switch' }))
    expect(await screen.findByText('studio is unreachable - not done')).toBeInTheDocument()
  })
})
