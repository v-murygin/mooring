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

const MAC_UA = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 Safari/605.1.15'

async function createCode(ua: string, touch: number) {
  vi.stubGlobal('navigator', { userAgent: ua, maxTouchPoints: touch })
  vi.stubGlobal('fetch', vi.fn().mockImplementation(async (url: string, init?: RequestInit) => {
    if (url === '/_api/config') return reply({ install_command: 'x' })
    if (url === '/_api/machines' && init?.method === 'POST') {
      return reply({ machine_id: 9, code: 'ABCD2345', expires_at: '2026-11-20T12:00:00Z' }, 201)
    }
    return reply({}, 404)
  }))
  render(<AddMachine onAdded={() => {}} />)
  fireEvent.click(screen.getByRole('button', { name: 'Add machine' }))
  fireEvent.change(screen.getByLabelText(/Name/), { target: { value: 'studio' } })
  fireEvent.click(screen.getByRole('button', { name: 'Create code' }))
  await screen.findByText('ABCD2345')
}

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
    expect(screen.getByText(`mooring pair ABCD-1234 --server ${window.location.origin}`)).toBeInTheDocument()
    expect(screen.getByText('mooring install --watchdog')).toBeInTheDocument()
    expect(onAdded).toHaveBeenCalledOnce()
    const post = fetchMock.mock.calls.find(([, init]) => init?.method === 'POST')!
    expect(JSON.parse(post[1].body)).toEqual({ name: 'studio' })

    fireEvent.click(screen.getByRole('button', { name: 'Close' }))
    await waitFor(() => expect(screen.queryByText('ABCD-1234')).toBeNull())
    fireEvent.click(screen.getByRole('button', { name: 'Add machine' }))
    expect(screen.getByLabelText(/Name/)).toHaveValue('')
    expect(screen.queryByText('ABCD-1234')).toBeNull()
    expect(screen.queryByText(/mooring pair/)).toBeNull()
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

  it('a Mac browser shows Open in Mooring with the pair link', async () => {
    await createCode(MAC_UA, 0)
    const link = screen.getByRole('link', { name: 'Open in Mooring' })
    expect(link).toHaveAccessibleDescription(/Opens the Mac app with the code filled in/)
    expect(screen.getByText('Opens the Mac app with the code filled in. Needs the app on this Mac.'))
      .toBeInTheDocument()
  })

  it('the pair link still uses wm-murygin', async () => {
    await createCode(MAC_UA, 0)
    const link = screen.getByRole('link', { name: 'Open in Mooring' })
    expect(link.getAttribute('href')).toMatch(/^wm-murygin:\/\/pair\?/)
  })

  it('the link carries the shown code and this origin', async () => {
    await createCode(MAC_UA, 0)
    const href = screen.getByRole('link', { name: 'Open in Mooring' }).getAttribute('href')!
    const url = new URL(href)
    expect(url.searchParams.get('code')).toBe('ABCD2345')
    expect(url.searchParams.get('server')).toBe(window.location.origin)
  })

  it('a phone shows no Open in Mooring', async () => {
    await createCode('Mozilla/5.0 (iPhone; CPU iPhone OS 18_0 like Mac OS X)', 5)
    expect(screen.queryByRole('link', { name: 'Open in Mooring' })).toBeNull()
    expect(screen.queryByText(/Opens the Mac app/)).toBeNull()
  })

  it('the three copy lines stay', async () => {
    await createCode(MAC_UA, 0)
    expect(screen.getByText(`mooring pair ABCD2345 --server ${window.location.origin}`)).toBeInTheDocument()
    expect(screen.getByText('mooring install --watchdog')).toBeInTheDocument()
    expect(screen.getByText("uv tool install 'x'")).toBeInTheDocument()
  })
})
