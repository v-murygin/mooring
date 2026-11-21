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

  it('an unreadable machine list is not an empty one', async () => {
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () => new Response(JSON.stringify({
      core: { ok: true, db: 'ok', outbox_undelivered: 0, outbox_oldest_age_seconds: null },
      machines: null,
    }), { status: 200 })))
    render(<Health />)
    expect(await screen.findByText(/machine list could not be read/)).toBeInTheDocument()
  })
})
