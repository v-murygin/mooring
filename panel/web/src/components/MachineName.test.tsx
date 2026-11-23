import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import { MachineName } from './MachineName'

function reply(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

const machine = { id: 5, name: 'laptop' }

function open(onRenamed = vi.fn()) {
  render(<MachineName machine={machine} onRenamed={onRenamed} />)
  fireEvent.click(screen.getByRole('button', { name: 'Rename' }))
  return { onRenamed, input: screen.getByLabelText('Machine name') as HTMLInputElement }
}

describe('MachineName', () => {
  it('Rename turns the heading into the form', () => {
    render(<MachineName machine={machine} onRenamed={() => {}} />)
    expect(screen.getByRole('heading', { name: 'laptop' })).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Rename' }))
    expect(screen.queryByRole('heading', { name: 'laptop' })).toBeNull()
    expect(screen.getByLabelText('Machine name')).toHaveValue('laptop')
    expect(screen.getByRole('button', { name: 'Save' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Cancel' })).toBeInTheDocument()
  })

  it('Enter saves and Esc cancels', async () => {
    const fetchMock = vi.fn().mockResolvedValue(reply({}))
    vi.stubGlobal('fetch', fetchMock)
    const { onRenamed, input } = open()
    fireEvent.change(input, { target: { value: 'air' } })
    // Enter in a one-field form is the browser's own submit of the form; jsdom has no key
    // to press, so the submit event is what Enter delivers.
    fireEvent.submit(input.closest('form')!)
    await waitFor(() => expect(onRenamed).toHaveBeenCalledOnce())
    const [url, init] = fetchMock.mock.calls[0]
    expect(url).toBe('/_api/machines/5')
    expect(init.method).toBe('PATCH')
    expect(JSON.parse(init.body)).toEqual({ name: 'air' })

    cleanup()
    const second = open()
    fireEvent.keyDown(second.input, { key: 'Escape' })
    expect(screen.queryByLabelText('Machine name')).toBeNull()
    expect(screen.getByRole('heading', { name: 'laptop' })).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledOnce()
  })

  it('Save is disabled while unchanged or empty', () => {
    const { input } = open()
    const save = screen.getByRole('button', { name: 'Save' })
    expect(save).toBeDisabled()
    fireEvent.change(input, { target: { value: '   ' } })
    expect(save).toBeDisabled()
    fireEvent.change(input, { target: { value: ' laptop ' } })
    expect(save).toBeDisabled()
    fireEvent.change(input, { target: { value: 'air' } })
    expect(save).toBeEnabled()
  })

  it('focus returns to Rename after Save and Cancel', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply({})))
    open()
    fireEvent.click(screen.getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Rename' })).toHaveFocus())

    fireEvent.click(screen.getByRole('button', { name: 'Rename' }))
    fireEvent.change(screen.getByLabelText('Machine name'), { target: { value: 'air' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    await waitFor(() => expect(screen.getByRole('button', { name: 'Rename' })).toHaveFocus())
    expect(screen.queryByLabelText('Machine name')).toBeNull()
  })

  it("core's error shows under the field", async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(
      reply({ detail: 'Another machine already has this name' }, 409)))
    const { onRenamed, input } = open()
    fireEvent.change(input, { target: { value: 'studio' } })
    fireEvent.click(screen.getByRole('button', { name: 'Save' }))
    const error = await screen.findByText('Another machine already has this name')
    expect(error).toHaveAttribute('role', 'alert')
    expect(screen.getByLabelText('Machine name')).toHaveAccessibleDescription(
      'Another machine already has this name')
    expect(onRenamed).not.toHaveBeenCalled()
  })
})
