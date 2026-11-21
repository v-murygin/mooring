import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render as plainRender, screen } from '@testing-library/react'
import type { ReactElement } from 'react'
import { MemoryRouter } from 'react-router-dom'

import { Health } from './Health'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

// Health's phone header links back to Settings, so it needs a router.
const render = (ui: ReactElement) => plainRender(<MemoryRouter>{ui}</MemoryRouter>)

describe('Health', () => {
  it('health shows undelivered count', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => new Response(JSON.stringify({
      core: { ok: true, db: 'ok', outbox_undelivered: 7, outbox_oldest_age_seconds: 125 },
      machines: [{ machine_id: 4, name: 'studio', online: true, last_seen_at: new Date().toISOString() }],
    }), { status: 200 })))
    render(<Health />)
    expect(await screen.findByText('7')).toBeInTheDocument()
    expect(screen.getByText('2m')).toBeInTheDocument()
    expect(screen.getByText('studio')).toBeInTheDocument()
  })

  it('an outbox that is not empty and old gets the warn dot, a young one does not', async () => {
    const serve = (undelivered: number, age: number | null) => vi.stubGlobal('fetch', vi.fn().mockImplementation(
      async () => new Response(JSON.stringify({
        core: { ok: true, db: 'ok', outbox_undelivered: undelivered, outbox_oldest_age_seconds: age },
        machines: [],
      }), { status: 200 })))
    serve(3, 301)
    const { unmount, container } = render(<Health />)
    await screen.findByText('Undelivered')
    expect(container.querySelector('[data-lamp="warn"]')).not.toBeNull()
    unmount()
    serve(3, 299)
    const young = render(<Health />)
    await screen.findByText('Undelivered')
    expect(young.container.querySelector('[data-lamp="warn"]')).toBeNull()
  })

  it('core is a lamp and a sentence; not ok is said in words', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => new Response(JSON.stringify({
      core: { ok: false, db: 'down', outbox_undelivered: 0, outbox_oldest_age_seconds: null },
      machines: [],
    }), { status: 200 })))
    render(<Health />)
    expect(await screen.findByRole('heading', { name: 'core not ok' })).toBeInTheDocument()
    expect(screen.getByText('down')).toBeInTheDocument()
  })

  it('an unreadable machine list is not an empty one', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => new Response(JSON.stringify({
      core: { ok: true, db: 'ok', outbox_undelivered: 0, outbox_oldest_age_seconds: null },
      machines: null,
    }), { status: 200 })))
    render(<Health />)
    expect(await screen.findByText(/machine list could not be read/)).toBeInTheDocument()
  })
})
