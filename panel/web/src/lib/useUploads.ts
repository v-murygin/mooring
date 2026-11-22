import { useCallback, useMemo, useSyncExternalStore } from 'react'

import { ApiError } from '@/api/client'
import { uploadAttachment } from '@/api/sessions'
import { downscale, isHeic, MAX_IMAGE_BYTES, NOT_THIS_KIND, UPLOAD_IMAGE_TYPES } from '@/lib/images'

/** A file on its way to the session's Mac (spec P5), as its chip shows it.
 *  `progress` is 0..1; `error` is the chip's words and `retry` whether its
 *  Retry button is offered; `path` is the absolute path the agent wrote it to,
 *  once `done`; `inserted` says the path went into the box. */
export type UploadItem = {
  id: string
  name: string
  image: boolean
  preview: string | null
  state: 'preparing' | 'uploading' | 'done' | 'failed'
  progress: number
  error: string | null
  retry: boolean
  path: string | null
  inserted: boolean
}

/** A file other than an image is at most this large (spec P5). */
export const MAX_FILE_BYTES = 10 * 1024 * 1024
/** At most this many files go with one message (spec P5). */
export const MAX_FILES = 10

export const TOO_LARGE = 'Too large'
export const MAC_OFFLINE = 'Mac offline'
export const TRY_AGAIN = 'Upload failed - try again'
/** Status 0: the request never reached the panel - the network, or an
 *  expired Access sign-in answering the XHR with a redirect it cannot follow.
 *  Never an agent's refusal (F9 review M4). */
export const CHECK_CONNECTION = 'Upload failed - check the connection'
/** The shim's or agent's refusal for a session that takes no files (an
 *  external or ended one, or one this agent does not run). */
export const NOT_THIS_SESSION = 'This session cannot take attachments'

/** The agent keeps at most this many characters of a name, extension
 *  included (`attachments.MAX_NAME_CHARS`). */
const MAX_NAME_CHARS = 80

/** The extensions the agent keeps (F7); a name without one is refused
 *  (`bad_name`), so every upload is named with one. */
const EXTENSIONS = ['png', 'jpg', 'jpeg', 'gif', 'webp', 'pdf', 'txt', 'md', 'log', 'json', 'csv', 'yaml', 'yml', 'diff', 'patch']
const EXTENSION_BY_TYPE: Record<string, string> = {
  'image/png': 'png', 'image/jpeg': 'jpg', 'image/gif': 'gif', 'image/webp': 'webp',
  'application/pdf': 'pdf', 'text/plain': 'txt', 'text/markdown': 'md', 'application/json': 'json',
  'text/csv': 'csv', 'text/yaml': 'yaml', 'application/yaml': 'yaml', 'application/x-yaml': 'yaml',
  'text/x-yaml': 'yaml', 'text/x-diff': 'diff', 'text/x-patch': 'patch', 'text/x-log': 'log',
}
/** The types the shim reads as they are; a file of another type with an
 *  allowlisted extension goes up untyped, and the shim types it by the name. */
const SHIM_TYPES = new Set([...UPLOAD_IMAGE_TYPES, ...Object.keys(EXTENSION_BY_TYPE)])

function extension(name: string): string | null {
  const dot = name.lastIndexOf('.')
  return dot > 0 ? name.slice(dot + 1).toLowerCase() : null
}

function stem(name: string): string {
  const dot = name.lastIndexOf('.')
  return (dot > 0 ? name.slice(0, dot) : name) || 'file'
}

/** The name an upload carries: an image that was re-encoded takes the
 *  extension of its new type; a file whose own extension is not on the list
 *  gets its type's; null when neither is known (refused here, never sent).
 *  The stem is cut so the whole name fits what the agent keeps - a long name
 *  would otherwise pass the shim's header limit and be refused. */
export function uploadName(name: string, type: string, reencoded: boolean): string | null {
  const own = extension(name)
  const byType = EXTENSION_BY_TYPE[type]
  const fit = (base: string, ext: string) => `${[...base].slice(0, MAX_NAME_CHARS - ext.length - 1).join('')}.${ext}`
  if (reencoded && byType) return fit(stem(name), byType)
  if (own && EXTENSIONS.includes(own)) return fit(stem(name), name.slice(name.lastIndexOf('.') + 1))
  return byType ? fit(name || 'file', byType) : null
}

/** The text without the path a removed upload put in it, and the one space
 *  that kept it apart; the text as it is when the path is gone already. */
export function withoutPath(text: string, path: string): string {
  const at = text.indexOf(path)
  if (at < 0) return text
  const end = at + path.length
  if (text[end] === ' ') return text.slice(0, at) + text.slice(end + 1)
  if (at > 0 && text[at - 1] === ' ') return text.slice(0, at - 1) + text.slice(end)
  return text.slice(0, at) + text.slice(end)
}

function failure(err: unknown): { error: string; retry: boolean } {
  if (!(err instanceof ApiError)) return { error: TRY_AGAIN, retry: true }
  if (err.status === 0) return { error: CHECK_CONNECTION, retry: true }
  if (err.status === 503) return { error: MAC_OFFLINE, retry: true }
  if (err.status === 413) return { error: TOO_LARGE, retry: false }
  if (err.status === 415) return { error: NOT_THIS_KIND, retry: false }
  if (err.status === 409 && (err.detail === 'too_large' || err.detail === 'quota')) {
    return { error: TOO_LARGE, retry: false }
  }
  if ((err.status === 409 && err.detail === 'bad_name') || err.status === 400) {
    return { error: NOT_THIS_KIND, retry: false }
  }
  if (err.status === 409 && (err.detail === 'not_mapped' || err.detail === 'this session cannot take attachments')) {
    return { error: NOT_THIS_SESSION, retry: false }
  }
  return { error: TRY_AGAIN, retry: true }
}

// --- the store: one list per session, shared by every part of the composer
// (the Attach button adds, the chips show) and kept across a tab switch. The
// bytes stay only until their upload lands.

type Entry = { item: UploadItem; blob: Blob | null; sendName: string | null }

const lists = new Map<number, Entry[]>()
const snapshots = new Map<number, UploadItem[]>()
const listeners = new Map<number, Set<() => void>>()
const EMPTY: UploadItem[] = []

/** A session whose composer has been off screen this long, with nothing in
 *  flight, has its chips (and any bytes kept for Retry) dropped - all but a
 *  landed path not yet in the box, which waits for the owner to come back
 *  (its bytes are gone already). The strip never renders an ended session
 *  (its dock is replaced in the same render), so the time away is what
 *  tells. */
const IDLE_MS = 60 * 60_000
const mounted = new Map<number, number>()
const leftAt = new Map<number, number>()

function pruneIdle() {
  const now = Date.now()
  for (const [sessionId, at] of leftAt) {
    if ((mounted.get(sessionId) ?? 0) > 0 || now - at < IDLE_MS) continue
    const list = entries(sessionId)
    if (list.some((e) => e.item.state === 'preparing' || e.item.state === 'uploading')) continue
    const waiting = list.filter((e) => e.item.state === 'done' && !e.item.inserted)
    for (const e of list) if (!waiting.includes(e)) revoke(e.item)
    if (waiting.length > 0) {
      if (waiting.length < list.length) publish(sessionId, waiting)
      continue
    }
    lists.delete(sessionId)
    snapshots.delete(sessionId)
    leftAt.delete(sessionId)
  }
}

/** A composer for the session is on screen (call `leave` when it goes). */
export function enter(sessionId: number) {
  mounted.set(sessionId, (mounted.get(sessionId) ?? 0) + 1)
  leftAt.delete(sessionId)
  pruneIdle()
}

export function leave(sessionId: number) {
  const left = (mounted.get(sessionId) ?? 1) - 1
  mounted.set(sessionId, left)
  if (left <= 0) leftAt.set(sessionId, Date.now())
}

function entries(sessionId: number): Entry[] {
  return lists.get(sessionId) ?? []
}

function publish(sessionId: number, next: Entry[]) {
  lists.set(sessionId, next)
  snapshots.set(sessionId, next.map((e) => e.item))
  for (const listener of [...(listeners.get(sessionId) ?? [])]) listener()
}

function patch(sessionId: number, id: string, change: Partial<Omit<Entry, 'item'>> & { item?: Partial<UploadItem> }) {
  const list = entries(sessionId)
  if (!list.some((e) => e.item.id === id)) return
  publish(sessionId, list.map((e) => (e.item.id === id
    ? { ...e, ...change, item: { ...e.item, ...change.item } }
    : e)))
}

function find(sessionId: number, id: string): Entry | undefined {
  return entries(sessionId).find((e) => e.item.id === id)
}

function revoke(item: UploadItem) {
  if (item.preview) URL.revokeObjectURL(item.preview)
}

function newId(): string {
  return Math.random().toString(36).slice(2, 10) + Date.now().toString(36)
}

async function send(sessionId: number, id: string) {
  const entry = find(sessionId, id)
  if (!entry?.blob || !entry.sendName) return
  patch(sessionId, id, { item: { state: 'uploading', progress: 0, error: null, retry: false } })
  const body = SHIM_TYPES.has(entry.blob.type) ? entry.blob : new Blob([entry.blob])
  try {
    const out = await uploadAttachment(sessionId, body, entry.sendName, (progress) => {
      patch(sessionId, id, { item: { progress } })
    })
    patch(sessionId, id, { blob: null, item: { state: 'done', progress: 1, path: out.path } })
  } catch (err) {
    patch(sessionId, id, { item: { state: 'failed', ...failure(err) } })
  }
}

async function prepare(sessionId: number, id: string, file: File) {
  const image = file.type.startsWith('image/') || isHeic(file)
  let blob: Blob = file
  if (image) {
    try {
      blob = await downscale(file)
    } catch (err) {
      patch(sessionId, id, { item: { state: 'failed', error: (err as Error).message, retry: false } })
      return
    }
    if (blob.size > MAX_IMAGE_BYTES) {
      patch(sessionId, id, { item: { state: 'failed', error: TOO_LARGE, retry: false } })
      return
    }
  } else if (file.size > MAX_FILE_BYTES) {
    patch(sessionId, id, { item: { state: 'failed', error: TOO_LARGE, retry: false } })
    return
  }
  const sendName = uploadName(file.name, blob.type, blob !== file)
  if (!sendName) {
    patch(sessionId, id, { item: { state: 'failed', error: NOT_THIS_KIND, retry: false } })
    return
  }
  const preview = image ? URL.createObjectURL(blob) : null
  if (!find(sessionId, id)) {
    if (preview) URL.revokeObjectURL(preview)
    return
  }
  patch(sessionId, id, { blob, sendName, item: { preview, name: sendName } })
  await send(sessionId, id)
}

function add(sessionId: number, files: File[]) {
  pruneIdle()
  const fresh = files.map((file): Entry => ({
    blob: null,
    sendName: null,
    item: {
      id: newId(), name: file.name || 'file', image: file.type.startsWith('image/') || isHeic(file),
      preview: null, state: 'preparing', progress: 0, error: null, retry: false, path: null,
      inserted: false,
    },
  }))
  publish(sessionId, [...entries(sessionId), ...fresh])
  fresh.forEach((entry, i) => { void prepare(sessionId, entry.item.id, files[i]) })
}

function remove(sessionId: number, id: string) {
  const entry = find(sessionId, id)
  if (!entry) return
  revoke(entry.item)
  // An upload still in flight lands on the Mac anyway; its answer finds no
  // entry here and is dropped (the agent's sweep deletes the file).
  publish(sessionId, entries(sessionId).filter((e) => e.item.id !== id))
}

function retry(sessionId: number, id: string) {
  const entry = find(sessionId, id)
  if (entry?.item.state === 'failed' && entry.item.retry) void send(sessionId, id)
}

/** Records that the upload's path went into the box, so a composer mounted
 *  again does not put it there twice. True only for the call that flipped
 *  it: the caller inserts the path only then. */
export function markInserted(sessionId: number, id: string): boolean {
  const entry = find(sessionId, id)
  if (!entry || entry.item.inserted) return false
  patch(sessionId, id, { item: { inserted: true } })
  return true
}

/** After a message is sent: the uploads whose paths went with it (are in
 *  `sentText`) leave the row; one whose path the owner deleted, one still on
 *  its way and a failed one stay. */
export function clearSent(sessionId: number, sentText: string) {
  const list = entries(sessionId)
  const sent = list.filter((e) => e.item.inserted && e.item.path !== null && sentText.includes(e.item.path))
  if (sent.length === 0) return
  for (const e of sent) revoke(e.item)
  publish(sessionId, list.filter((e) => !sent.includes(e)))
}

function subscribe(sessionId: number, listener: () => void): () => void {
  const set = listeners.get(sessionId) ?? new Set()
  set.add(listener)
  listeners.set(sessionId, set)
  return () => { set.delete(listener) }
}

/** The session's uploads (spec P5). Every caller for one session sees the
 *  same list: the Attach button adds to it and the chips read it. `add`
 *  starts each file at once (downscaled first when it is an image), `remove`
 *  drops a chip, `retry` sends a failed one again when its error allows. */
export function useUploads(sessionId: number): {
  items: UploadItem[]
  add(files: File[]): void
  remove(id: string): void
  retry(id: string): void
} {
  const items = useSyncExternalStore(
    useCallback((listener: () => void) => subscribe(sessionId, listener), [sessionId]),
    () => snapshots.get(sessionId) ?? EMPTY,
  )
  return useMemo(() => ({
    items,
    add: (files: File[]) => add(sessionId, files),
    remove: (id: string) => remove(sessionId, id),
    retry: (id: string) => retry(sessionId, id),
  }), [items, sessionId])
}
