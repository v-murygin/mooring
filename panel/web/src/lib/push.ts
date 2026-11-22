/** Web push on this browser (spec P13): what the browser can do, its one
 *  subscription, and the label core stores for it. Nothing here talks to the
 *  panel; `api/push.ts` does that. */

import { readJson, removeKey, writeJson } from '@/lib/storage'

export type PushSupport = 'ok' | 'unsupported' | 'install-first' | 'denied'

/** The service worker the build emits at the site root (`dist/sw.js`). */
export const SW_URL = '/sw.js'

function isIos(): boolean {
  const ua = navigator.userAgent
  // iPadOS asks for desktop pages and names itself a Mac; a Mac has no touch screen.
  return /iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)
}

function installed(): boolean {
  const standalone = (navigator as Navigator & { standalone?: boolean }).standalone
  return standalone === true || (window.matchMedia?.('(display-mode: standalone)').matches ?? false)
}

/** Whether this browser can take a push now. iOS 16.4+ pushes only to a web
 *  app opened from the Home Screen, and Safari hides the push API in a tab
 *  there - so a missing API on an iPhone that is not installed is
 *  `install-first`, not `unsupported`. */
export function pushSupport(): PushSupport {
  const capable =
    'serviceWorker' in navigator && typeof window.PushManager !== 'undefined' && typeof window.Notification !== 'undefined'
  if (!capable) return isIos() && !installed() ? 'install-first' : 'unsupported'
  return Notification.permission === 'denied' ? 'denied' : 'ok'
}

/** Registers `/sw.js` for the whole origin, only where push exists. A failed
 *  registration (the dev server has no worker) is dropped: nothing else on the
 *  page depends on it. */
export function registerServiceWorker(): void {
  if (!('serviceWorker' in navigator) || typeof window.PushManager === 'undefined') return
  navigator.serviceWorker.register(SW_URL, { scope: '/' }).catch(() => {})
}

/** A VAPID public key (base64url, as `GET /_api/push/config` answers) as bytes. */
export function keyBytes(base64url: string): Uint8Array<ArrayBuffer> {
  const b64 = base64url.replace(/-/g, '+').replace(/_/g, '/')
  const raw = atob(b64 + '='.repeat((4 - (b64.length % 4)) % 4))
  const out = new Uint8Array(new ArrayBuffer(raw.length))
  for (let i = 0; i < raw.length; i++) out[i] = raw.charCodeAt(i)
  return out
}

function sameKey(current: ArrayBuffer | null | undefined, wanted: Uint8Array): boolean {
  if (!current || current.byteLength !== wanted.length) return false
  const bytes = new Uint8Array(current)
  return bytes.every((b, i) => b === wanted[i])
}

/** This browser's current subscription, or null (none, or no worker yet). */
export async function currentSubscription(): Promise<PushSubscription | null> {
  if (!('serviceWorker' in navigator)) return null
  const registration = await navigator.serviceWorker.getRegistration()
  return (await registration?.pushManager.getSubscription()) ?? null
}

/** Asks for permission, then subscribes this browser to `publicKey`. An
 *  existing subscription to the same key is reused; one to another key (the
 *  panel's keys were changed) is dropped first. Rejects with
 *  `Error('denied')` when the owner refuses, `Error('dismissed')` when the
 *  prompt is closed unanswered.
 *
 *  The permission prompt is the FIRST thing awaited: Safari shows it only
 *  inside the tap that asked, so nothing may be awaited before it. */
export async function subscribe(publicKey: string): Promise<PushSubscription> {
  const permission = await Notification.requestPermission()
  if (permission === 'denied') throw new Error('denied')
  if (permission !== 'granted') throw new Error('dismissed')
  await navigator.serviceWorker.register(SW_URL, { scope: '/' })
  const registration = await navigator.serviceWorker.ready
  const key = keyBytes(publicKey)
  const existing = await registration.pushManager.getSubscription()
  if (existing) {
    if (sameKey(existing.options.applicationServerKey, key)) return existing
    await existing.unsubscribe()
  }
  return registration.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: key })
}

/** Drops this browser's subscription; nothing to do when there is none. */
export async function unsubscribe(): Promise<void> {
  const subscription = await currentSubscription()
  await subscription?.unsubscribe()
}

/** Which stored subscription is this browser's (spec 2.5 key `wm.push`): the
 *  `{id}` core answered for it and the endpoint it was for. Core's list names
 *  only an endpoint's host, so this is the one way to find "this device" in
 *  it. Valid only while the browser still holds that endpoint. */
export type ThisDevice = { id: number; endpoint: string }

const DEVICE_KEY = 'wm.push'

export function loadThisDevice(): ThisDevice | null {
  const value = readJson<Partial<ThisDevice> | null>(DEVICE_KEY, null)
  return typeof value?.id === 'number' && typeof value.endpoint === 'string'
    ? { id: value.id, endpoint: value.endpoint }
    : null
}

export function saveThisDevice(value: ThisDevice): void {
  writeJson(DEVICE_KEY, value)
}

export function forgetThisDevice(): void {
  removeKey(DEVICE_KEY)
}

/** A short name for a device from its user agent, for the Devices list:
 *  "iPhone", "iPad", "Mac Safari", "Mac Chrome", "Android Chrome"... Every
 *  iOS browser is Safari underneath, so an iPhone is just "iPhone". */
export function deviceLabel(ua: string): string {
  if (/iPhone|iPod/.test(ua)) return 'iPhone'
  if (/iPad/.test(ua)) return 'iPad'
  const device =
    /Android/.test(ua) ? 'Android'
      : /Macintosh|Mac OS X/.test(ua) ? 'Mac'
        : /Windows/.test(ua) ? 'Windows'
          : /CrOS/.test(ua) ? 'Chromebook'
            : /Linux/.test(ua) ? 'Linux'
              : null
  const browser =
    /Edg\//.test(ua) ? 'Edge'
      : /OPR\//.test(ua) ? 'Opera'
        : /Firefox\//.test(ua) ? 'Firefox'
          : /Chrome\//.test(ua) ? 'Chrome'
            : /Safari\//.test(ua) ? 'Safari'
              : null
  if (device && browser) return `${device} ${browser}`
  return device ?? browser ?? 'Browser'
}
