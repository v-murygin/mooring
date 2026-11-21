import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'

import { FolderPicker } from './FolderPicker'

function reply(body: unknown, status = 200) {
  return new Response(JSON.stringify(body), { status })
}

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

describe('FolderPicker', () => {
  it('browse starts at ~/Development and marks git repos', async () => {
    const fetchMock = vi.fn().mockImplementation(async (url: string) =>
      url.includes(encodeURIComponent('~/Development/app'))
        ? reply({ entries: [] })
        : reply({ entries: [{ name: 'app', git: true }, { name: 'notes', git: false }] }))
    vi.stubGlobal('fetch', fetchMock)
    const onPick = vi.fn()
    render(<FolderPicker machineId={4} start="~/Development" onPick={onPick} />)
    expect(await screen.findByRole('button', { name: /app/ })).toBeInTheDocument()
    expect(fetchMock.mock.calls[0][0]).toBe(`/_api/machines/4/folders?path=${encodeURIComponent('~/Development')}`)
    // exactly one entry carries the git mark, and it is the repo
    expect(screen.getAllByText('git')).toHaveLength(1)
    expect(screen.getByRole('button', { name: /app/ })).toHaveTextContent('git')
    expect(screen.getByRole('button', { name: /notes/ })).not.toHaveTextContent('git')

    fireEvent.click(screen.getByRole('button', { name: /app/ }))
    expect(await screen.findByText('~/Development/app')).toBeInTheDocument()
    expect(fetchMock).toHaveBeenCalledTimes(2)
    fireEvent.click(screen.getByRole('button', { name: 'Use this folder' }))
    expect(onPick).toHaveBeenCalledWith('~/Development/app')
  })

  it('up goes one level and stops at the top', async () => {
    const fetchMock = vi.fn().mockImplementation(async () => reply({ entries: [] }))
    vi.stubGlobal('fetch', fetchMock)
    render(<FolderPicker machineId={4} start="~/Development" onPick={() => {}} />)
    await screen.findByText('Nothing in this folder.')
    fireEvent.click(screen.getByRole('button', { name: 'Up' }))
    expect(await screen.findByText('~')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Up' })).toBeDisabled()
  })

  it('a 504 says the machine did not answer', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply({ detail: 'machine unreachable' }, 504)))
    render(<FolderPicker machineId={4} start="~/Development" onPick={() => {}} />)
    expect(await screen.findByText('The machine did not answer in 15 s')).toBeInTheDocument()
  })
})
