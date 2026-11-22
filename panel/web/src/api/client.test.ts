import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError, fetchJson } from '@/api/client'

afterEach(() => { vi.unstubAllGlobals() })

describe('fetchJson', () => {
  it("keeps the server's detail only when it is words", async () => {
    // FastAPI's 422 says a list of objects, which once printed "[object Object]" (F25 M1).
    const answers = [
      { status: 422, body: { detail: [{ loc: ['path', 'session_id'], msg: 'not an int' }] } },
      { status: 404, body: { detail: 'session not found' } },
    ]
    for (const { status, body } of answers) {
      vi.stubGlobal('fetch', vi.fn(async () => new Response(JSON.stringify(body), { status })))
      const err = await fetchJson('/sessions/1').catch((e: unknown) => e)
      expect(err).toBeInstanceOf(ApiError)
      expect((err as ApiError).message).toBe(typeof body.detail === 'string' ? body.detail : 'error')
      expect((err as ApiError).detail).toBe(typeof body.detail === 'string' ? body.detail : undefined)
    }
  })
})
