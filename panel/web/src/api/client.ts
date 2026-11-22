import { reloadForAccess } from '@/lib/access'

export class ApiError extends Error {
  constructor(readonly code: string, readonly status: number, readonly detail?: string) {
    super(detail || code)
  }
}

const NOT_JSON = Symbol('not json')

function parse(text: string): unknown {
  if (!text) return null
  try {
    return JSON.parse(text)
  } catch {
    return NOT_JSON
  }
}

function accessError(): ApiError {
  reloadForAccess()
  return new ApiError('access', 0)
}

/** Every browser call goes to `/_api` on the panel's own origin. A non-2xx
 *  answer becomes an `ApiError` carrying the status and the server's `detail`.
 *  An answer from Cloudflare Access instead of the panel (a redirect to sign
 *  in, its HTML page, or the panel's own `access_required`) reloads the page
 *  and throws `ApiError('access', 0)`. The panel's `bad_origin` and `Access not
 *  configured` stay ordinary errors: a reload cannot fix them. */
export async function fetchJson<T>(path: string, init?: RequestInit): Promise<T> {
  const resp = await fetch(`/_api${path}`, {
    credentials: 'same-origin',
    redirect: 'manual',
    ...init,
  })
  if (resp.type === 'opaqueredirect') throw accessError()
  const body = parse(await resp.text().catch(() => ''))
  // A validation refusal's `detail` is a list of objects, not words to show.
  const said = body === NOT_JSON ? undefined : (body as { detail?: unknown } | null)?.detail
  const detail = typeof said === 'string' ? said : undefined
  if (resp.status === 401 || resp.status === 403) {
    if (body === NOT_JSON || detail === 'access_required') throw accessError()
  }
  if (!resp.ok) throw new ApiError('error', resp.status, detail)
  if (body === NOT_JSON) throw accessError()
  return body as T
}

/** A WebSocket URL is absolute, so it is built from `window.location`. */
export function socketUrl(path: string): string {
  const scheme = window.location.protocol === 'https:' ? 'wss' : 'ws'
  return `${scheme}://${window.location.host}${path}`
}
