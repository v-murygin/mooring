import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import { AccountSelect, AccountSwitch, switchWarning } from './AccountSwitch'

const machine = {
  id: 4,
  name: 'studio',
  non_ended_sessions: 3,
  accounts: [
    { agent: 'claude', id: 1, label: 'a@x', active: true, signed_in: true, usage: null },
    { agent: 'claude', id: 2, label: 'work', active: false, signed_in: true, usage: null },
    { agent: 'codex', id: 1, label: 'me@example.com', active: true, signed_in: true, usage: null },
    { agent: 'codex', id: 2, label: 'Codex 2', active: false, signed_in: false, usage: null },
  ],
}

function reply(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status })
}

beforeEach(() => {
  // Radix Select reads these; jsdom has neither.
  Element.prototype.scrollIntoView = () => {}
  Element.prototype.hasPointerCapture = () => false
  Element.prototype.releasePointerCapture = () => {}
})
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
    render(<AccountSwitch machine={machine} agent="claude" onSwitched={onSwitched} />)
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
      accounts: [
        { ...machine.accounts[0], usage: { fiveHour: { pct: 12 }, sevenDay: { pct: 91 } } },
        ...machine.accounts.slice(1),
      ],
    }
    const onSwitched = vi.fn()
    const fetchMock = vi.fn().mockImplementation(async (url: string) =>
      url.includes('/commands/')
        ? reply({ command: { id: 'c', type: 'switch_account', status: 'done', detail: null } })
        : reply({ command_id: 'c' }, 201))
    vi.stubGlobal('fetch', fetchMock)
    render(<AccountSwitch machine={withUsage} agent="claude" onSwitched={onSwitched} rows />)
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

  it("AccountSelect has a visible Account label and starts on the Mac's active account", () => {
    render(<AccountSelect machine={machine} agent="claude" value={null} onChange={() => {}} />)
    expect(screen.getByText('Account')).toBeVisible()
    expect(screen.getByLabelText('Account')).toHaveTextContent("The Mac's active account (#1)")
    expect(screen.queryByText(/does not follow/)).toBeNull()
  })

  it('AccountSelect says a pinned session does not follow a switch, and never warns of one', () => {
    const { rerender } = render(<AccountSelect machine={machine} agent="claude" value={2} onChange={() => {}} />)
    expect(screen.getByLabelText('Account')).toHaveTextContent('Pin to #2 - work')
    expect(screen.getByText("A pinned session stays on #2 and does not follow a switch of the Mac's account."))
      .toBeInTheDocument()
    expect(screen.queryByText(/Switching studio/)).toBeNull()
    // The active account can be pinned too.
    rerender(<AccountSelect machine={machine} agent="claude" value={1} onChange={() => {}} />)
    expect(screen.getByLabelText('Account')).toHaveTextContent('Pin to #1 - a@x')
  })

  it('AccountSwitch names its buttons with the verb it is given', () => {
    render(<AccountSwitch machine={machine} agent="claude" verb="Continue as" />)
    expect(screen.getByRole('button', { name: 'Continue as #2 - work' })).toBeInTheDocument()
  })

  it("Codex's accounts are rows with their sign-in state and no Switch: the Mac's switch is cswap's", () => {
    render(<AccountSwitch machine={machine} agent="codex" rows title="Codex accounts" />)
    expect(screen.getByText('Codex accounts')).toBeInTheDocument()
    expect(screen.getByText('me@example.com')).toBeInTheDocument()
    expect(screen.getByText('Codex 2')).toBeInTheDocument()
    expect(screen.getByText('signed out')).toBeInTheDocument()
    expect(screen.queryByText('a@x')).toBeNull()
    expect(screen.queryAllByRole('button')).toHaveLength(0)
  })

  it("AccountSelect lists only the agent's accounts", () => {
    render(<AccountSelect machine={machine} agent="codex" value={2} onChange={() => {}} />)
    expect(screen.getByLabelText('Account')).toHaveTextContent('Pin to #2 - Codex 2')
  })

  it('AccountSelect lists a signed-out account but cannot pick it, and the Continue as buttons skip it', async () => {
    const out = { ...machine, accounts: [
      ...machine.accounts,
      { agent: 'claude', id: 3, label: 'old', active: false, signed_in: false, usage: null },
    ] }
    render(<AccountSelect machine={out} agent="claude" value={null} onChange={() => {}} />)
    fireEvent.keyDown(screen.getByLabelText('Account'), { key: 'ArrowDown' })
    const option = await screen.findByRole('option', { name: 'Pin to #3 - old (signed out)' })
    expect(option).toHaveAttribute('aria-disabled', 'true')
    expect(screen.getByRole('option', { name: 'Pin to #2 - work' })).not.toHaveAttribute('aria-disabled', 'true')
    cleanup()
    render(<AccountSwitch machine={out} agent="claude" verb="Continue as" />)
    expect(screen.getByRole('button', { name: 'Continue as #2 - work' })).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /#3/ })).toBeNull()
  })

  it('an expired switch says the machine is unreachable', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async (url: string) =>
      url.includes('/commands/')
        ? reply({ command: { id: 'c', type: 'switch_account', status: 'expired', detail: null } })
        : reply({ command_id: 'c' }, 201)))
    render(<AccountSwitch machine={machine} agent="claude" />)
    fireEvent.click(screen.getByRole('button', { name: /Switch to #2/ }))
    fireEvent.click(screen.getByRole('button', { name: 'Switch' }))
    expect(await screen.findByText('studio is unreachable - not done')).toBeInTheDocument()
  })
})
