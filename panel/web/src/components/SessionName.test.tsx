import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import { SessionName } from './SessionName'

function reply(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

type Named = { id: number; title: string | null; agent_title: string | null }

function open(session: Named, onRenamed = vi.fn()) {
  render(<SessionName session={session} onRenamed={onRenamed} />)
  fireEvent.click(screen.getByRole('button', { name: 'Rename' }))
  return { onRenamed, input: screen.getByLabelText('Session name') as HTMLInputElement }
}

function sent(fetchMock: ReturnType<typeof vi.fn>) {
  const [url, init] = fetchMock.mock.calls[0]
  return { url: String(url), body: JSON.parse(init.body) }
}

describe('SessionName', () => {
  it("shows the owner's name, else the agent's, else cs-N", () => {
    const { rerender } = render(<SessionName session={{ id: 3, title: 'Mine', agent_title: 'Agent' }} onRenamed={() => {}} />)
    expect(screen.getByText('Mine')).toBeInTheDocument()
    rerender(<SessionName session={{ id: 3, title: null, agent_title: 'Agent' }} onRenamed={() => {}} />)
    expect(screen.getByText('Agent')).toBeInTheDocument()
    rerender(<SessionName session={{ id: 3, title: null, agent_title: null }} onRenamed={() => {}} />)
    expect(screen.getByText('cs-3')).toBeInTheDocument()
  })

  it("the form starts from the shown name and saves the new one", async () => {
    const fetchMock = vi.fn().mockResolvedValue(reply({ session: {} }))
    vi.stubGlobal('fetch', fetchMock)
    const { onRenamed, input } = open({ id: 3, title: null, agent_title: 'Agent' })
    expect(input).toHaveValue('Agent')
    // the agent's name as it is is not saved as the owner's
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    expect(screen.queryByRole('button', { name: "Use the agent's name" })).toBeNull()
    fireEvent.change(input, { target: { value: '  Login bug ' } })
    fireEvent.submit(input.closest('form')!)
    await waitFor(() => expect(onRenamed).toHaveBeenCalled())
    expect(sent(fetchMock)).toEqual({ url: '/_api/sessions/3/title', body: { title: 'Login bug' } })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Rename' })).toHaveFocus())
  })

  it("Use the agent's name clears the owner's", async () => {
    const fetchMock = vi.fn().mockResolvedValue(reply({ session: {} }))
    vi.stubGlobal('fetch', fetchMock)
    const { onRenamed } = open({ id: 3, title: 'Mine', agent_title: 'Agent' })
    fireEvent.click(screen.getByRole('button', { name: "Use the agent's name" }))
    await waitFor(() => expect(onRenamed).toHaveBeenCalled())
    expect(sent(fetchMock).body).toEqual({ title: null })
  })

  it('Save is off while unchanged, and Esc cancels', () => {
    const { input } = open({ id: 3, title: 'Mine', agent_title: null })
    expect(screen.getByRole('button', { name: 'Save' })).toBeDisabled()
    fireEvent.keyDown(input, { key: 'Escape' })
    expect(screen.queryByLabelText('Session name')).toBeNull()
    expect(screen.getByText('Mine')).toBeInTheDocument()
  })

  it("core's refusal shows under the field", async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply({ detail: 'title must be a string or null' }, 400)))
    const { input } = open({ id: 3, title: null, agent_title: null })
    fireEvent.change(input, { target: { value: 'x' } })
    fireEvent.submit(input.closest('form')!)
    expect(await screen.findByRole('alert')).toBeInTheDocument()
    expect(input).toHaveAttribute('aria-invalid', 'true')
  })
})
