import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import {
  deviceLabel, forgetThisDevice, keyBytes, loadThisDevice, pushSupport, saveThisDevice, subscribe,
} from './push'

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

const UA = {
  iphone: 'Mozilla/5.0 (iPhone; CPU iPhone OS 18_1 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Mobile/15E148 Safari/604.1',
  ipad: 'Mozilla/5.0 (iPad; CPU OS 17_0 like Mac OS X) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/17.0 Mobile/15E148 Safari/604.1',
  macSafari: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/18.1 Safari/605.1.15',
  macChrome: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
  macFirefox: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10.15; rv:133.0) Gecko/20100101 Firefox/133.0',
  macEdge: 'Mozilla/5.0 (Macintosh; Intel Mac OS X 10_15_7) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36 Edg/131.0.0.0',
  android: 'Mozilla/5.0 (Linux; Android 14; Pixel 8) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Mobile Safari/537.36',
  windowsChrome: 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36',
}

describe('deviceLabel', () => {
  it('names the device, and the browser where it differs', () => {
    expect(deviceLabel(UA.iphone)).toBe('iPhone')
    expect(deviceLabel(UA.ipad)).toBe('iPad')
    expect(deviceLabel(UA.macSafari)).toBe('Mac Safari')
    expect(deviceLabel(UA.macChrome)).toBe('Mac Chrome')
    expect(deviceLabel(UA.macFirefox)).toBe('Mac Firefox')
    expect(deviceLabel(UA.macEdge)).toBe('Mac Edge')
    expect(deviceLabel(UA.android)).toBe('Android Chrome')
    expect(deviceLabel(UA.windowsChrome)).toBe('Windows Chrome')
    expect(deviceLabel('curl/8.0')).toBe('Browser')
  })
})

describe('pushSupport', () => {
  const nav = navigator as unknown as Record<string, unknown>
  const win = window as unknown as Record<string, unknown>
  let ua = UA.macSafari
  let touch = 0

  beforeEach(() => {
    vi.spyOn(navigator, 'userAgent', 'get').mockImplementation(() => ua)
    Object.defineProperty(navigator, 'maxTouchPoints', { configurable: true, get: () => touch })
  })
  afterEach(() => {
    vi.restoreAllMocks()
    delete nav.serviceWorker
    delete win.PushManager
    delete win.Notification
    delete nav.standalone
    delete nav.maxTouchPoints
    ua = UA.macSafari
    touch = 0
  })

  const capable = (permission: NotificationPermission) => {
    Object.defineProperty(navigator, 'serviceWorker', { value: {}, configurable: true })
    win.PushManager = function PushManager() {}
    win.Notification = { permission }
  }

  it('a browser without the push API is unsupported', () => {
    expect(pushSupport()).toBe('unsupported')
  })

  it('an iPhone not opened from the Home Screen is install-first', () => {
    ua = UA.iphone
    expect(pushSupport()).toBe('install-first')
  })

  it('an iPad asking for desktop pages is still iOS', () => {
    ua = UA.macSafari
    touch = 5
    expect(pushSupport()).toBe('install-first')
  })

  it('an installed iPhone without the API is unsupported (iOS before 16.4)', () => {
    ua = UA.iphone
    nav.standalone = true
    expect(pushSupport()).toBe('unsupported')
  })

  it('a blocked permission is denied, otherwise ok', () => {
    capable('denied')
    expect(pushSupport()).toBe('denied')
    capable('default')
    expect(pushSupport()).toBe('ok')
    capable('granted')
    expect(pushSupport()).toBe('ok')
  })
})

describe('subscribe', () => {
  const KEY = 'BAECAwQ' // bytes 04 01 02 03 04
  const win = window as unknown as Record<string, unknown>
  afterEach(() => {
    delete (navigator as unknown as Record<string, unknown>).serviceWorker
    delete win.Notification
  })

  function setup(permission: NotificationPermission, existing: { key: number[] } | null) {
    const order: string[] = []
    const made = { endpoint: 'https://push.example/new', unsubscribe: vi.fn() }
    const old = existing && {
      endpoint: 'https://push.example/old',
      options: { applicationServerKey: new Uint8Array(existing.key).buffer },
      unsubscribe: vi.fn(async () => true),
    }
    const pushManager = {
      getSubscription: vi.fn(async () => old),
      subscribe: vi.fn(async () => made),
    }
    win.Notification = {
      requestPermission: vi.fn(async () => { order.push('permission'); return permission }),
    }
    Object.defineProperty(navigator, 'serviceWorker', {
      configurable: true,
      value: {
        register: vi.fn(async () => { order.push('register') }),
        ready: Promise.resolve({ pushManager }),
      },
    })
    return { order, pushManager, old, made }
  }

  it('asks for permission before anything else, then subscribes with the key bytes', async () => {
    const { order, pushManager, made } = setup('granted', null)
    await expect(subscribe(KEY)).resolves.toBe(made)
    expect(order).toEqual(['permission', 'register'])
    const options = pushManager.subscribe.mock.calls[0] as unknown as [PushSubscriptionOptionsInit]
    expect(options[0].userVisibleOnly).toBe(true)
    expect(Array.from(options[0].applicationServerKey as Uint8Array)).toEqual([4, 1, 2, 3, 4])
  })

  it('reuses a subscription to the same key and replaces one to another key', async () => {
    const same = setup('granted', { key: [4, 1, 2, 3, 4] })
    await expect(subscribe(KEY)).resolves.toBe(same.old)
    expect(same.pushManager.subscribe).not.toHaveBeenCalled()

    const other = setup('granted', { key: [9, 9] })
    await expect(subscribe(KEY)).resolves.toBe(other.made)
    expect(other.old!.unsubscribe).toHaveBeenCalled()
  })

  it('a refused or dismissed prompt rejects and subscribes nothing', async () => {
    const denied = setup('denied', null)
    await expect(subscribe(KEY)).rejects.toThrow('denied')
    expect(denied.pushManager.subscribe).not.toHaveBeenCalled()
    setup('default', null)
    await expect(subscribe(KEY)).rejects.toThrow('dismissed')
  })
})

describe('keyBytes and this device', () => {
  beforeEach(stubStorage)
  afterEach(() => vi.unstubAllGlobals())

  it('decodes base64url without padding', () => {
    expect(Array.from(keyBytes('_-8'))).toEqual([255, 239])
  })

  it('remembers this device under wm.push and forgets it', () => {
    expect(loadThisDevice()).toBeNull()
    saveThisDevice({ id: 7, endpoint: 'https://push.example/a' })
    expect(JSON.parse(localStorage.getItem('wm.push')!)).toEqual({ id: 7, endpoint: 'https://push.example/a' })
    expect(loadThisDevice()).toEqual({ id: 7, endpoint: 'https://push.example/a' })
    localStorage.setItem('wm.push', '{"id":"7"}')
    expect(loadThisDevice()).toBeNull()
    forgetThisDevice()
    expect(localStorage.getItem('wm.push')).toBeNull()
  })
})
