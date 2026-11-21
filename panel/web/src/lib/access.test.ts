import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { ApiError, fetchJson } from '@/api/client'

const reload = vi.fn()
const realLocation = window.location

function answer(fields: Partial<Omit<Response, 'body'>> & { body?: string }): Response {
  const { body = '', ...rest } = fields
  return {
    type: 'basic',
    status: 200,
    ok: true,
    text: async () => body,
    ...rest,
  } as Response
}

function json(status: number, value: unknown): Response {
  return new Response(JSON.stringify(value), {
    status,
    headers: { 'content-type': 'application/json' },
  })
}

beforeEach(() => {
  sessionStorage.clear()
  reload.mockReset()
  Object.defineProperty(window, 'location', {
    configurable: true,
    value: { ...realLocation, reload },
  })
})

afterEach(() => {
  vi.unstubAllGlobals()
  vi.useRealTimers()
  Object.defineProperty(window, 'location', { configurable: true, value: realLocation })
})

async function accessError(promise: Promise<unknown>): Promise<ApiError> {
  const err = await promise.then(
    () => null,
    (e: unknown) => e,
  )
  expect(err).toBeInstanceOf(ApiError)
  return err as ApiError
}

describe('fetchJson and Access', () => {
  it('reloads on an opaque redirect', async () => {
    const fetch = vi.fn(async () => answer({ type: 'opaqueredirect', status: 0, ok: false }))
    vi.stubGlobal('fetch', fetch)
    const err = await accessError(fetchJson('/sessions'))
    expect(err.code).toBe('access')
    expect(reload).toHaveBeenCalledTimes(1)
    expect(fetch).toHaveBeenCalledWith(
      '/_api/sessions',
      expect.objectContaining({ redirect: 'manual', credentials: 'same-origin' }),
    )
  })

  it('reloads on an html answer from Access', async () => {
    vi.stubGlobal(
      'fetch',
      vi.fn(
        async () =>
          new Response('<html>sign in</html>', {
            status: 200,
            headers: { 'content-type': 'text/html' },
          }),
      ),
    )
    expect((await accessError(fetchJson('/sessions'))).code).toBe('access')
    expect(reload).toHaveBeenCalledTimes(1)
  })

  it('reloads on an access_required 403', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(403, { detail: 'access_required' })))
    expect((await accessError(fetchJson('/sessions'))).code).toBe('access')
    expect(reload).toHaveBeenCalledTimes(1)
  })

  it('reloads on a 401 that is not json', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => answer({ status: 401, ok: false, body: 'nope' })))
    expect((await accessError(fetchJson('/sessions'))).code).toBe('access')
    expect(reload).toHaveBeenCalledTimes(1)
  })

  it('does not reload in a loop', async () => {
    vi.useFakeTimers({ toFake: ['Date'] })
    vi.setSystemTime(new Date('2026-11-20T10:00:00Z'))
    vi.stubGlobal(
      'fetch',
      vi.fn(async () => answer({ type: 'opaqueredirect', status: 0, ok: false })),
    )
    await accessError(fetchJson('/sessions'))
    vi.setSystemTime(new Date('2026-11-20T10:00:20Z'))
    await accessError(fetchJson('/sessions'))
    expect(reload).toHaveBeenCalledTimes(1)
    vi.setSystemTime(new Date('2026-11-20T10:00:31Z'))
    await accessError(fetchJson('/sessions'))
    expect(reload).toHaveBeenCalledTimes(2)
  })

  it('a bad_origin 403 is an ordinary error', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(403, { detail: 'bad_origin' })))
    const err = await accessError(fetchJson('/sessions', { method: 'POST' }))
    expect(err.code).toBe('error')
    expect(err.status).toBe(403)
    expect(err.detail).toBe('bad_origin')
    expect(reload).not.toHaveBeenCalled()
  })

  it('an unconfigured Access 403 is an ordinary error', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(403, { detail: 'Access not configured' })))
    const err = await accessError(fetchJson('/sessions'))
    expect(err.code).toBe('error')
    expect(reload).not.toHaveBeenCalled()
  })

  it('a json answer is returned and an empty 2xx body is null', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(200, { sessions: [] })))
    expect(await fetchJson('/sessions')).toEqual({ sessions: [] })
    vi.stubGlobal('fetch', vi.fn(async () => new Response(null, { status: 204 })))
    expect(await fetchJson('/sessions/1/stop', { method: 'POST' })).toBeNull()
    expect(reload).not.toHaveBeenCalled()
  })

  it('a 502 with a detail stays an ordinary error', async () => {
    vi.stubGlobal('fetch', vi.fn(async () => json(502, { detail: 'core unreachable' })))
    const err = await accessError(fetchJson('/sessions'))
    expect([err.code, err.status, err.detail]).toEqual(['error', 502, 'core unreachable'])
    expect(reload).not.toHaveBeenCalled()
  })
})
