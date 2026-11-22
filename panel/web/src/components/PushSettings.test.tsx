import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import { ApiError } from '@/api/client'
import type { PushSubscriptionRow } from '@/api/push'
import type { PushSupport } from '@/lib/push'

const api = vi.hoisted(() => ({
  getPushConfig: vi.fn(),
  listPushSubscriptions: vi.fn(),
  addPushSubscription: vi.fn(),
  removePushSubscription: vi.fn(),
  sendTestPush: vi.fn(),
}))
vi.mock('@/api/push', () => api)

const browser = vi.hoisted(() => ({
  support: 'ok' as PushSupport,
  sub: null as PushSubscription | null,
  subscribe: vi.fn(),
  unsubscribe: vi.fn(),
}))
vi.mock('@/lib/push', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/lib/push')>()),
  pushSupport: () => browser.support,
  currentSubscription: async () => browser.sub,
  subscribe: browser.subscribe,
  unsubscribe: browser.unsubscribe,
}))

import { PushSettings } from './PushSettings'

const KEY = 'BPublicKeyFromThePanel'
const ENDPOINT = 'https://web.push.apple.com/abc'
const JSON_SUB = { endpoint: ENDPOINT, keys: { p256dh: 'p'.repeat(87), auth: 'a'.repeat(22) } }
const fakeSub = { endpoint: ENDPOINT, toJSON: () => JSON_SUB } as unknown as PushSubscription

const row = (id: number, label: string | null, extra: Partial<PushSubscriptionRow> = {}): PushSubscriptionRow => ({
  id, endpoint_host: 'web.push.apple.com', label, created_at: new Date(Date.now() - 3_600_000).toISOString(),
  last_ok_at: null, failures: 0, ...extra,
})

let rows: PushSubscriptionRow[] = []
let store: Map<string, string>
// Node's own `localStorage` global shadows jsdom's and is unusable here.
function stubStorage() {
  store = new Map()
  vi.stubGlobal('localStorage', {
    getItem: (k: string) => store.get(k) ?? null,
    setItem: (k: string, v: string) => { store.set(k, v) },
    removeItem: (k: string) => { store.delete(k) },
    clear: () => store.clear(),
    key: (i: number) => [...store.keys()][i] ?? null,
    get length() { return store.size },
  })
}

beforeEach(() => {
  stubStorage()
  rows = [row(1, 'Mac Chrome', { endpoint_host: 'fcm.googleapis.com' })]
  browser.support = 'ok'
  browser.sub = null
  api.getPushConfig.mockResolvedValue({ public_key: KEY })
  api.listPushSubscriptions.mockImplementation(async () => rows)
  api.addPushSubscription.mockImplementation(async (_sub: PushSubscriptionJSON, label: string) => {
    rows = [...rows, row(5, label)]
    return { id: 5 }
  })
  api.removePushSubscription.mockImplementation(async (id: number) => {
    rows = rows.filter((r) => r.id !== id)
  })
  browser.subscribe.mockImplementation(async () => {
    browser.sub = fakeSub
    return fakeSub
  })
  browser.unsubscribe.mockImplementation(async () => { browser.sub = null })
  vi.spyOn(navigator, 'userAgent', 'get').mockReturnValue(
    'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1')
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
  vi.clearAllMocks()
  vi.unstubAllGlobals()
})

const mount = async () => {
  render(<MemoryRouter><PushSettings /></MemoryRouter>)
  await act(async () => {})
}
const theSwitch = () => screen.getByRole('button', { name: 'Push notifications on this device' })

describe('PushSettings', () => {
  it('a browser without web push says so and the switch is off', async () => {
    browser.support = 'unsupported'
    await mount()
    expect(screen.getByText('This browser has no web push')).toBeInTheDocument()
    expect(theSwitch()).toBeDisabled()
    expect(theSwitch()).toHaveAttribute('aria-pressed', 'false')
  })

  it('an iPhone not installed to the Home Screen is told to add it first', async () => {
    browser.support = 'install-first'
    await mount()
    expect(screen.getByText('Add the panel to the Home Screen, open it from there, then turn this on')).toBeInTheDocument()
    expect(theSwitch()).toBeDisabled()
  })

  it('a blocked permission says where to unblock it', async () => {
    browser.support = 'denied'
    await mount()
    expect(screen.getByText('Notifications are blocked for this site in the browser settings')).toBeInTheDocument()
    expect(theSwitch()).toBeDisabled()
  })

  it('a panel without VAPID keys says push is not configured', async () => {
    api.getPushConfig.mockResolvedValue({ public_key: null })
    await mount()
    expect(screen.getByText('Push is not configured on this panel')).toBeInTheDocument()
    expect(theSwitch()).toBeDisabled()
  })

  it('turning on posts the subscription with the device label and marks this device', async () => {
    await mount()
    expect(theSwitch()).toBeEnabled()
    await act(async () => { fireEvent.click(theSwitch()) })
    expect(browser.subscribe).toHaveBeenCalledWith(KEY)
    expect(api.addPushSubscription).toHaveBeenCalledWith(JSON_SUB, 'iPhone')
    expect(JSON.parse(localStorage.getItem('wm.push')!)).toEqual({ id: 5, endpoint: ENDPOINT })
    expect(theSwitch()).toHaveAttribute('aria-pressed', 'true')
    const devices = screen.getByRole('region', { name: 'Devices' })
    expect(within(devices).getByText('iPhone (this device)')).toBeInTheDocument()
    expect(within(devices).getByText('Mac Chrome')).toBeInTheDocument()
  })

  it('turning off deletes it in core and unsubscribes the browser', async () => {
    browser.sub = fakeSub
    rows = [...rows, row(5, 'iPhone')]
    localStorage.setItem('wm.push', JSON.stringify({ id: 5, endpoint: ENDPOINT }))
    await mount()
    expect(theSwitch()).toHaveAttribute('aria-pressed', 'true')
    await act(async () => { fireEvent.click(theSwitch()) })
    expect(api.removePushSubscription).toHaveBeenCalledWith(5)
    expect(browser.unsubscribe).toHaveBeenCalled()
    expect(localStorage.getItem('wm.push')).toBeNull()
    expect(theSwitch()).toHaveAttribute('aria-pressed', 'false')
  })

  it('a device removed elsewhere reads off here, and turning on stores it again', async () => {
    browser.sub = fakeSub
    localStorage.setItem('wm.push', JSON.stringify({ id: 4, endpoint: ENDPOINT }))
    await mount()
    expect(theSwitch()).toHaveAttribute('aria-pressed', 'false')
    await act(async () => { fireEvent.click(theSwitch()) })
    expect(api.addPushSubscription).toHaveBeenCalled()
    expect(theSwitch()).toHaveAttribute('aria-pressed', 'true')
  })

  it('a subscription with no stored link is stored again with this device label on load', async () => {
    browser.sub = fakeSub
    await mount()
    expect(api.addPushSubscription).toHaveBeenCalledWith(JSON_SUB, 'iPhone')
    expect(JSON.parse(localStorage.getItem('wm.push')!)).toEqual({ id: 5, endpoint: ENDPOINT })
    expect(theSwitch()).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByText('iPhone (this device)')).toBeInTheDocument()
  })

  it('a link for an older endpoint (a renewed subscription) is relinked to the current one', async () => {
    browser.sub = fakeSub
    localStorage.setItem('wm.push', JSON.stringify({ id: 4, endpoint: 'https://web.push.apple.com/old' }))
    await mount()
    expect(api.addPushSubscription).toHaveBeenCalledTimes(1)
    expect(JSON.parse(localStorage.getItem('wm.push')!)).toEqual({ id: 5, endpoint: ENDPOINT })
    expect(theSwitch()).toHaveAttribute('aria-pressed', 'true')
  })

  it('a device that is already gone from core still turns off cleanly', async () => {
    browser.sub = fakeSub
    rows = [...rows, row(5, 'iPhone')]
    localStorage.setItem('wm.push', JSON.stringify({ id: 5, endpoint: ENDPOINT }))
    api.removePushSubscription.mockRejectedValue(new ApiError('error', 404, 'not found'))
    await mount()
    await act(async () => { fireEvent.click(theSwitch()) })
    expect(browser.unsubscribe).toHaveBeenCalled()
    expect(localStorage.getItem('wm.push')).toBeNull()
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('a device that is on can be turned off while the list cannot be loaded', async () => {
    browser.sub = fakeSub
    localStorage.setItem('wm.push', JSON.stringify({ id: 5, endpoint: ENDPOINT }))
    api.listPushSubscriptions.mockRejectedValue(new ApiError('error', 502, 'core unreachable'))
    api.getPushConfig.mockRejectedValue(new ApiError('error', 502, 'core unreachable'))
    await mount()
    expect(screen.getByText('core unreachable')).toBeInTheDocument()
    expect(theSwitch()).toBeEnabled()
    expect(theSwitch()).toHaveAttribute('aria-pressed', 'true')
    await act(async () => { fireEvent.click(theSwitch()) })
    expect(api.removePushSubscription).toHaveBeenCalledWith(5)
    expect(browser.unsubscribe).toHaveBeenCalled()
    expect(theSwitch()).toHaveAttribute('aria-pressed', 'false')
  })

  it('a dismissed prompt leaves the switch off with a note', async () => {
    browser.subscribe.mockRejectedValue(new Error('dismissed'))
    await mount()
    await act(async () => { fireEvent.click(theSwitch()) })
    expect(api.addPushSubscription).not.toHaveBeenCalled()
    expect(screen.getByText('Notifications were not allowed')).toBeInTheDocument()
    expect(theSwitch()).toHaveAttribute('aria-pressed', 'false')
  })

  it('"Send a test" sends to this device and says what happened', async () => {
    browser.sub = fakeSub
    rows = [row(5, 'iPhone')]
    localStorage.setItem('wm.push', JSON.stringify({ id: 5, endpoint: ENDPOINT }))
    api.sendTestPush.mockResolvedValueOnce('ok').mockResolvedValueOnce('gone')
    await mount()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Send a test' })) })
    expect(api.sendTestPush).toHaveBeenCalledWith(ENDPOINT)
    expect(screen.getByText('Test sent - it should arrive in a few seconds')).toBeInTheDocument()
    await act(async () => { fireEvent.click(screen.getByRole('button', { name: 'Send a test' })) })
    expect(screen.getByText(/no longer knows this device/)).toBeInTheDocument()
  })

  it('no test button while push is off', async () => {
    await mount()
    expect(screen.queryByRole('button', { name: 'Send a test' })).toBeNull()
  })

  it('Remove asks first, then deletes another device', async () => {
    rows = [row(1, 'Mac Chrome', { last_ok_at: new Date().toISOString(), failures: 2 })]
    await mount()
    expect(screen.getByText(/last delivered/)).toBeInTheDocument()
    expect(screen.getByText(/2 failed/)).toBeInTheDocument()
    fireEvent.click(screen.getByRole('button', { name: 'Remove Mac Chrome' }))
    const dialog = screen.getByRole('dialog')
    await act(async () => { fireEvent.click(within(dialog).getByRole('button', { name: 'Remove' })) })
    expect(api.removePushSubscription).toHaveBeenCalledWith(1)
    expect(browser.unsubscribe).not.toHaveBeenCalled()
    expect(screen.getByText('No devices yet')).toBeInTheDocument()
  })
})
