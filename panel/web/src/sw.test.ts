/// <reference types="node" />
import { describe, expect, it, vi } from 'vitest'
import { dirname } from 'node:path'
import { fileURLToPath } from 'node:url'

import {
  install, onNotificationClick, onPush, onSubscriptionChange, type WorkerScope,
} from './sw'

const ORIGIN = 'https://agents.example'

function scope(windows: { url: string; focus: () => Promise<unknown>; navigate: (u: string) => Promise<unknown> }[] = []) {
  const listeners: Record<string, (event: never) => void> = {}
  const s = {
    location: { origin: ORIGIN },
    registration: {
      showNotification: vi.fn(async () => {}),
      pushManager: { subscribe: vi.fn() },
    },
    clients: {
      matchAll: vi.fn(async () => windows),
      openWindow: vi.fn(async () => null),
      claim: vi.fn(async () => {}),
    },
    skipWaiting: vi.fn(async () => {}),
    addEventListener: vi.fn((type: string, fn: (event: never) => void) => { listeners[type] = fn }),
    fetch: vi.fn(),
  }
  return { s, listeners, ws: s as unknown as WorkerScope }
}

function waitable() {
  const work: Promise<unknown>[] = []
  return { work, waitUntil: (p: Promise<unknown>) => { work.push(p) } }
}

const pushEvent = (data: unknown) => ({ ...waitable(), data: { json: () => data } })

describe('service worker', () => {
  it('push shows title, body, tag session-<id>', async () => {
    const { s, ws } = scope()
    const event = pushEvent({ title: 'Session 412 needs you', body: 'x'.repeat(300), url: '/sessions/412', kind: 'needs_input', session_id: 412 })
    onPush(ws, event)
    await Promise.all(event.work)
    expect(s.registration.showNotification).toHaveBeenCalledTimes(1)
    const [title, options] = s.registration.showNotification.mock.calls[0] as unknown as [string, Record<string, unknown>]
    expect(title).toBe('Session 412 needs you')
    expect(options.body).toBe('x'.repeat(200))
    expect(options.tag).toBe('session-412')
    expect(options.renotify).toBe(true)
    expect(options.icon).toBe('/assets/icons/icon-192.png')
    expect(options.data).toEqual({ url: '/sessions/412' })
  })

  it('a machine notice has no session tag; an unreadable push still shows one', async () => {
    const { s, ws } = scope()
    const machine = pushEvent({ title: 'Mac offline', body: 'studio', url: '/machines', kind: 'machine_down', session_id: null })
    onPush(ws, machine)
    const broken = { ...waitable(), data: { json: () => { throw new SyntaxError('bad') } } }
    onPush(ws, broken)
    await Promise.all([...machine.work, ...broken.work])
    const calls = s.registration.showNotification.mock.calls as unknown as [string, Record<string, unknown>][]
    expect(calls[0][1].tag).toBeUndefined()
    expect(calls[0][1].renotify).toBeUndefined()
    expect(calls[0][1].data).toEqual({ url: '/machines' })
    expect(calls[1][0]).toBe('workflow-murygin')
    expect(calls[1][1].data).toEqual({ url: '/' })
  })

  it('notificationclick focuses an open window and navigates', async () => {
    const win = { url: `${ORIGIN}/sessions`, focus: vi.fn(async () => {}), navigate: vi.fn(async () => {}) }
    const other = { url: 'https://elsewhere.example/', focus: vi.fn(), navigate: vi.fn() }
    const { s, ws } = scope([other, win])
    const close = vi.fn()
    const event = { ...waitable(), notification: { data: { url: '/sessions/412' }, close } }
    onNotificationClick(ws, event)
    await Promise.all(event.work)
    expect(close).toHaveBeenCalled()
    expect(win.focus).toHaveBeenCalled()
    expect(win.navigate).toHaveBeenCalledWith(`${ORIGIN}/sessions/412`)
    expect(other.focus).not.toHaveBeenCalled()
    expect(s.clients.openWindow).not.toHaveBeenCalled()
  })

  it('a window that refuses navigate gets the page in a window opened for it', async () => {
    const win = { url: `${ORIGIN}/`, focus: vi.fn(async () => {}), navigate: vi.fn(async () => { throw new TypeError('not controlled') }) }
    const { s, ws } = scope([win])
    const event = { ...waitable(), notification: { data: { url: '/sessions/7' }, close: vi.fn() } }
    onNotificationClick(ws, event)
    await Promise.all(event.work)
    expect(win.focus).toHaveBeenCalled()
    expect(s.clients.openWindow).toHaveBeenCalledWith(`${ORIGIN}/sessions/7`)
  })

  it('a tap with no panel window open opens one; a foreign url opens the home page', async () => {
    const { s, ws } = scope()
    const event = { ...waitable(), notification: { data: { url: 'https://evil.example/x' }, close: vi.fn() } }
    onNotificationClick(ws, event)
    await Promise.all(event.work)
    expect(s.clients.openWindow).toHaveBeenCalledWith(`${ORIGIN}/`)
  })

  it('there is no fetch handler', () => {
    const { s, ws } = scope()
    install(ws)
    const types = s.addEventListener.mock.calls.map((c) => c[0])
    expect(types).toEqual(expect.arrayContaining(['push', 'notificationclick', 'pushsubscriptionchange']))
    expect(types).not.toContain('fetch')
  })

  it('pushsubscriptionchange stores the new subscription, best effort', async () => {
    const { s, ws } = scope()
    s.fetch.mockResolvedValue(new Response('{}', { status: 201 }))
    const json = { endpoint: 'https://push.example/renewed', keys: { p256dh: 'p', auth: 'a' } }
    const event = { ...waitable(), newSubscription: { toJSON: () => json } as unknown as PushSubscription }
    onSubscriptionChange(ws, event)
    await Promise.all(event.work)
    expect(s.fetch).toHaveBeenCalledWith('/_api/push/subscriptions', expect.objectContaining({ method: 'POST' }))
    const init = s.fetch.mock.calls[0][1] as RequestInit
    expect(JSON.parse(init.body as string)).toEqual(json)

    s.fetch.mockRejectedValue(new TypeError('offline'))
    const failing = { ...waitable(), newSubscription: { toJSON: () => json } as unknown as PushSubscription }
    onSubscriptionChange(ws, failing)
    await expect(Promise.all(failing.work)).resolves.toBeDefined()
  })

  // A classic worker cannot `import` or `export`: a module shared with the page
  // would become a chunk sw.js imports, the worker would fail to parse, and push
  // would stop without a word (the registration error is swallowed). This runs
  // the real build config, in memory, and reads the emitted sw.js.
  it('the built sw.js is a classic script with no import or export', async () => {
    const { build } = await import('vite')
    const root = dirname(dirname(fileURLToPath(import.meta.url)))
    const out = await build({ root, configFile: `${root}/vite.config.ts`, logLevel: 'silent', build: { write: false } })
    const chunks = (Array.isArray(out) ? out : [out]).flatMap((o) => ('output' in o ? o.output : []))
    const sw = chunks.find((c) => c.fileName === 'sw.js')
    expect(sw && sw.type === 'chunk').toBe(true)
    const code = sw!.type === 'chunk' ? sw!.code : ''
    expect(code).toContain('pushsubscriptionchange')
    expect(code).not.toMatch(/\b(import|export)\b/)
  }, 60000)
})
