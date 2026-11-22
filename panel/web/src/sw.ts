// The service worker, built to `dist/sw.js` (vite.config.ts, its own entry, no
// hash) and served by the panel at `/sw.js` with `Cache-Control: no-cache`.
//
// Push and notification taps ONLY (spec P13). THERE IS NO `fetch` HANDLER AND
// NO CACHE: every page load and every Access redirect goes to the network
// exactly as it did before this worker existed. A `fetch` listener here would
// put a stale shell between the owner and a fresh Access sign-in.
//
// This file imports nothing. A module it shared with the page would become a
// shared chunk the worker has to `import`, and a classic worker cannot.
//
// The types are local and minimal: the app's tsconfig compiles with the DOM
// library, which has no ServiceWorkerGlobalScope, and the two cannot be mixed.

/** What the panel's sender puts in a push (`wm_panel/push.py` `payload`). */
type Payload = {
  title?: unknown
  body?: unknown
  url?: unknown
  kind?: unknown
  session_id?: unknown
}

type Waitable = { waitUntil(work: Promise<unknown>): void }
export type PushEventLike = Waitable & { data: { json(): unknown } | null }
export type ClickEventLike = Waitable & { notification: { data?: unknown; close(): void } }
export type ChangeEventLike = Waitable & { newSubscription?: PushSubscription | null }

type WindowClientLike = {
  url: string
  focus(): Promise<unknown>
  navigate(url: string): Promise<unknown>
}

export type WorkerScope = {
  location: { origin: string }
  registration: {
    showNotification(title: string, options: Record<string, unknown>): Promise<void>
    pushManager: { subscribe(options: PushSubscriptionOptionsInit): Promise<PushSubscription> }
  }
  clients: {
    matchAll(options: { type: 'window'; includeUncontrolled: boolean }): Promise<readonly WindowClientLike[]>
    openWindow(url: string): Promise<unknown>
    claim(): Promise<void>
  }
  skipWaiting(): Promise<void>
  addEventListener(type: string, listener: (event: never) => void): void
  fetch(input: string, init?: RequestInit): Promise<Response>
}

const FALLBACK_TITLE = 'workflow-murygin'
const ICON = '/assets/icons/icon-192.png'
const BODY_CHARS = 200

function read(event: PushEventLike): Payload {
  try {
    const value = event.data?.json()
    return value && typeof value === 'object' ? (value as Payload) : {}
  } catch {
    return {}
  }
}

/** Only a path on this panel is opened; anything else lands on the home screen. */
function localPath(url: unknown): string {
  return typeof url === 'string' && url.startsWith('/') && !url.startsWith('//') ? url : '/'
}

/** A push always shows a notification - even an unreadable one - because a
 *  browser revokes a subscription whose pushes show nothing. Later pushes for
 *  one session replace the earlier one (`tag`) and still ring (`renotify`). */
export function onPush(scope: WorkerScope, event: PushEventLike): void {
  const data = read(event)
  const title = typeof data.title === 'string' && data.title ? data.title : FALLBACK_TITLE
  const body = typeof data.body === 'string' ? data.body.slice(0, BODY_CHARS) : ''
  const session = typeof data.session_id === 'number' ? data.session_id : null
  const options: Record<string, unknown> = {
    body,
    icon: ICON,
    badge: ICON,
    data: { url: localPath(data.url) },
  }
  if (session !== null) {
    options.tag = `session-${session}`
    options.renotify = true
  }
  event.waitUntil(scope.registration.showNotification(title, options))
}

async function focusOrOpen(scope: WorkerScope, path: string): Promise<void> {
  const url = new URL(path, scope.location.origin).href
  const windows = await scope.clients.matchAll({ type: 'window', includeUncontrolled: true })
  const open = windows.find((w) => w.url.startsWith(scope.location.origin))
  if (!open) {
    await scope.clients.openWindow(url)
    return
  }
  await open.focus()
  try {
    await open.navigate(url)
  } catch {
    // A window this worker does not control refuses `navigate`.
    await scope.clients.openWindow(url)
  }
}

/** A tap focuses an open panel window and sends it to the notification's page
 *  (`/sessions/<id>`, or `/machines` for a machine notice); with none open it
 *  opens one. */
export function onNotificationClick(scope: WorkerScope, event: ClickEventLike): void {
  event.notification.close()
  const data = event.notification.data as { url?: unknown } | undefined
  event.waitUntil(focusOrOpen(scope, localPath(data?.url)))
}

async function renew(scope: WorkerScope, event: ChangeEventLike): Promise<void> {
  let subscription = event.newSubscription ?? null
  if (!subscription) {
    const config = await scope.fetch('/_api/push/config', { credentials: 'same-origin' })
    const key = ((await config.json()) as { public_key?: unknown }).public_key
    if (typeof key !== 'string' || !key) return
    const b64 = key.replace(/-/g, '+').replace(/_/g, '/')
    const raw = atob(b64 + '='.repeat((4 - (b64.length % 4)) % 4))
    const bytes = Uint8Array.from(raw, (c) => c.charCodeAt(0))
    subscription = await scope.registration.pushManager.subscribe({
      userVisibleOnly: true,
      applicationServerKey: bytes,
    })
  }
  const json = subscription.toJSON()
  // No label: the worker cannot see the page's. Settings re-labels the row the
  // next time push is turned on there.
  await scope.fetch('/_api/push/subscriptions', {
    method: 'POST',
    credentials: 'same-origin',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ endpoint: json.endpoint, keys: json.keys }),
  })
}

/** The browser replaced the subscription: subscribe again and store it, best
 *  effort (an expired Access session or an offline phone just loses it). */
export function onSubscriptionChange(scope: WorkerScope, event: ChangeEventLike): void {
  event.waitUntil(renew(scope, event).catch(() => {}))
}

/** Wires the handlers. A new build's worker takes over at once (no cache to
 *  keep consistent), and claims open pages so a tap can `navigate` them. */
export function install(scope: WorkerScope): void {
  scope.addEventListener('install', () => { void scope.skipWaiting() })
  scope.addEventListener('activate', (event: Waitable) => event.waitUntil(scope.clients.claim()))
  scope.addEventListener('push', (event: PushEventLike) => onPush(scope, event))
  scope.addEventListener('notificationclick', (event: ClickEventLike) => onNotificationClick(scope, event))
  scope.addEventListener('pushsubscriptionchange', (event: ChangeEventLike) => onSubscriptionChange(scope, event))
}

// Only inside a real worker: a test imports the handlers without wiring them.
const global = globalThis as unknown as Partial<WorkerScope> & { importScripts?: unknown }
if (typeof global.importScripts === 'function' && global.registration && global.clients) {
  install(global as WorkerScope)
}
