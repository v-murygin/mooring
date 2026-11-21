import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import { AddMachine } from './AddMachine'

function reply(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('AddMachine', () => {
  it('add machine shows the code and the install line once', async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
      if (url === '/_api/config') {
        return reply({ install_command: 'git+ssh://git@github.com/o/r.git@v0.1.0#subdirectory=agent' })
      }
      if (url === '/_api/machines' && init?.method === 'POST') {
        return reply({ machine_id: 9, code: 'ABCD-1234', expires_at: '2026-11-20T12:00:00Z' }, 201)
      }
      return reply({}, 404)
    })
    vi.stubGlobal('fetch', fetchMock)
    const onAdded = vi.fn()
    render(<AddMachine onAdded={onAdded} />)
    fireEvent.click(screen.getByRole('button', { name: 'Add machine' }))
    fireEvent.change(screen.getByLabelText(/Name/), { target: { value: 'studio' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create code' }))

    expect(await screen.findByText('ABCD-1234')).toBeInTheDocument()
    expect(screen.getByText(
      "uv tool install 'git+ssh://git@github.com/o/r.git@v0.1.0#subdirectory=agent'")).toBeInTheDocument()
    expect(screen.getByText(`wm pair ABCD-1234 --server ${window.location.origin}`)).toBeInTheDocument()
    expect(screen.getByText('wm install --watchdog')).toBeInTheDocument()
    expect(onAdded).toHaveBeenCalledOnce()
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')!
    expect(JSON.parse(post[1].body)).toEqual({ name: 'studio' })

    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    await waitFor(() => expect(screen.queryByText('ABCD-1234')).toBeNull())
    fireEvent.click(screen.getByRole('button', { name: 'Add machine' }))
    expect(screen.getByLabelText(/Name/)).toHaveValue('')
    expect(screen.queryByText('ABCD-1234')).toBeNull()
    expect(screen.queryByText(/wm pair/)).toBeNull()
  })

  it('a refusal shows core detail and no code', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async (url: string) =>
      url === '/_api/config'
        ? reply({ install_command: 'x' })
        : reply({ detail: 'name already taken' }, 409)))
    render(<AddMachine onAdded={() => {}} />)
    fireEvent.click(screen.getByRole('button', { name: 'Add machine' }))
    fireEvent.change(screen.getByLabelText(/Name/), { target: { value: 'studio' } })
    fireEvent.click(screen.getByRole('button', { name: 'Create code' }))
    expect(await screen.findByText('name already taken')).toBeInTheDocument()
  })
})
