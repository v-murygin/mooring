import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { Health } from './Health'

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
})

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

  it('an outbox that is not empty and old gets the warn rail, a young one does not', async () => {
    const serve = (undelivered: number, age: number | null) => vi.stubGlobal('fetch', vi.fn().mockImplementation(
      async () => new Response(JSON.stringify({
        core: { ok: true, db: 'ok', outbox_undelivered: undelivered, outbox_oldest_age_seconds: age },
        machines: [],
      }), { status: 200 })))
    serve(3, 301)
    const { unmount } = render(<Health />)
    const tile = (await screen.findByText('undelivered')).closest('section')!
    expect(tile.className).toContain('border-l-st-warn')
    unmount()
    serve(3, 299)
    render(<Health />)
    expect((await screen.findByText('undelivered')).closest('section')!.className).not.toContain('border-l-st-warn')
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
