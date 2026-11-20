export class ApiError extends Error {
  constructor(readonly code: string, readonly status: number, readonly detail?: string) {
    super(detail || code)
  }
}

/** Every browser call goes to `/_api` on the panel's own origin. A non-2xx
 *  answer becomes an `ApiError` carrying the status and the server's `detail`. */
export async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`/_api${path}`, { credentials: 'same-origin', ...init })
  const body = await resp.json().catch(() => null)
  if (!resp.ok) throw new ApiError('error', resp.status, body?.detail)
  return body as T
}

/** A WebSocket URL is absolute, so it is built from `window.location`. */
export function socketUrl(path: string): string {
  const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws'
  return `${scheme}://${window.location.host}${path}`
}
