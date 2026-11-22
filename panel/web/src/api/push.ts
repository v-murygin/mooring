import { fetchJson } from '@/api/client'

/** Web push on this panel (spec P13). `public_key` is null when the panel has
 *  no VAPID keys: push is not configured, and the switch says so. */
export interface PushConfig {
  public_key: string | null
}

/** A stored subscription as core lists it: no keys, only the endpoint's host. */
export interface PushSubscriptionRow {
  id: number
  endpoint_host: string | null
  label: string | null
  created_at: string
  last_ok_at: string | null
  failures: number
}

/** What one test push did: `gone` means the push service forgot the
 *  subscription (the browser unsubscribed or expired it). */
export type PushTestResult = 'ok' | 'gone' | 'failed'

const send = <T>(method: string, path: string, body?: unknown) =>
  fetchJson<T>(path, {
    method,
    headers: { 'Content-Type': 'application/json' },
    body: body === undefined ? undefined : JSON.stringify(body),
  })

export const getPushConfig = () => fetchJson<PushConfig>('/push/config')

export async function listPushSubscriptions(): Promise<PushSubscriptionRow[]> {
  const data = await fetchJson<{ subscriptions: PushSubscriptionRow[] }>('/push/subscriptions')
  return data.subscriptions
}

/** Upserts by endpoint: subscribing the same browser twice keeps one row. */
export const addPushSubscription = (sub: PushSubscriptionJSON, label: string) =>
  send<{ id: number }>('POST', '/push/subscriptions', {
    endpoint: sub.endpoint,
    keys: { p256dh: sub.keys?.p256dh, auth: sub.keys?.auth },
    label,
  })

export async function removePushSubscription(id: number): Promise<void> {
  await send('DELETE', `/push/subscriptions/${id}`)
}

/** One push straight to a subscription core already stores (404 otherwise). */
export async function sendTestPush(endpoint: string): Promise<PushTestResult> {
  const data = await send<{ result: PushTestResult }>('POST', '/push/test', { endpoint })
  return data.result
}
