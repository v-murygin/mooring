import { afterEach, describe, expect, it, vi } from 'vitest'

import { ApiError } from '@/api/client'
import {
  answer, commandOutcomeText, listSessions, sessionSocketUrl, waitForCommand,
} from '@/api/sessions'

function reply(status: number, body: unknown) {
  return new Response(JSON.stringify(body), { status })
}

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
})

describe('sessions api', () => {
  it('listSessions builds the filter query', async () => {
    const fetchMock = vi.fn().mockImplementation(async () => reply(200, { sessions: [{ id: 1 }] }))
    vi.stubGlobal('fetch', fetchMock)
    const rows = await listSessions({ view: 'ended', machine_id: 2, origin: 'external' })
    expect(rows).toEqual([{ id: 1 }])
    expect(fetchMock.mock.calls[0][0]).toBe('/_api/sessions?view=ended&machine_id=2&origin=external')
    await listSessions()
    expect(fetchMock.mock.calls[1][0]).toBe('/_api/sessions')
  })

  it('answer surfaces a 409 as ApiError', async () => {
    vi.stubGlobal('fetch', vi.fn().mockResolvedValue(reply(409, { detail: 'not open' })))
    const err = await answer(7, { marker_id: 1, decision: 'allow', generation: 0 }).catch((e) => e)
    expect(err).toBeInstanceOf(ApiError)
    expect(err.status).toBe(409)
  })

  it('sessionSocketUrl uses wss on https', () => {
    const was = window.location
    vi.stubGlobal('location', { protocol: 'https:', host: 'agents.example' })
    expect(sessionSocketUrl(5)).toBe('wss://agents.example/ws/session/5')
    vi.stubGlobal('location', { protocol: 'http:', host: 'localhost:8080' })
    expect(sessionSocketUrl(5)).toBe('ws://localhost:8080/ws/session/5')
    vi.stubGlobal('location', was)
  })

  it('waitForCommand polls until expired and commandOutcomeText says unreachable', async () => {
    vi.useFakeTimers()
    const states = ['pending', 'claimed', 'expired']
    let n = 0
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () =>
      reply(200, { command: { id: 'c', type: 'switch_account', status: states[n++], detail: null } })))
    const pending = waitForCommand('c')
    await vi.advanceTimersByTimeAsync(4000)
    const status = await pending
    expect(status.status).toBe('expired')
    expect(n).toBe(3)
    expect(commandOutcomeText('studio', status)).toBe('studio is unreachable - not done')
    expect(commandOutcomeText('studio', { ...status, status: 'failed', detail: 'no cswap' }))
      .toBe('Failed: no cswap')
    expect(commandOutcomeText('studio', { ...status, status: 'done' })).toBeNull()
  })

  it('waitForCommand gives the last status when the ceiling passes', async () => {
    vi.useFakeTimers()
    vi.stubGlobal('fetch', vi.fn().mockImplementation(async () =>
      reply(200, { command: { id: 'c', type: 'start', status: 'claimed', detail: null } })))
    const pending = waitForCommand('c', { intervalMs: 1000, timeoutMs: 5000 })
    await vi.advanceTimersByTimeAsync(6000)
    expect((await pending).status).toBe('claimed')
  })
})
