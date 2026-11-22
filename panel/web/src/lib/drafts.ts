import { keysWithPrefix, readJson, removeKey, writeJson } from '@/lib/storage'

/** Unsent text, per session and for the New session form (spec P8), in this
 *  browser only: `wm.draft.<session id>` holds `{text, at}`, `wm.draft.new`
 *  holds `{prompt, title, at}`. `at` is this browser's clock in ms - drafts
 *  are pruned by it and never compared with core's times. */

const PREFIX = 'wm.draft.'
const MAX_AGE_MS = 30 * 24 * 60 * 60 * 1000
/** The message cap (`relay.MAX_KEYS_CHARS`): more could never be sent. */
export const MAX_DRAFT_CHARS = 8192

export type SessionDraft = { text: string; at: number }
export type NewDraft = { prompt: string; title: string; at: number }
export type Draft = SessionDraft | NewDraft

const keyOf = (id: number | 'new') => `${PREFIX}${id}`
const cap = (s: string) => s.slice(0, MAX_DRAFT_CHARS)

function valid(id: number | 'new', raw: unknown): Draft | null {
  if (!raw || typeof raw !== 'object') return null
  const d = raw as Record<string, unknown>
  if (typeof d.at !== 'number') return null
  if (id === 'new') {
    if (typeof d.prompt !== 'string' || typeof d.title !== 'string') return null
    return { prompt: d.prompt, title: d.title, at: d.at }
  }
  return typeof d.text === 'string' ? { text: d.text, at: d.at } : null
}

export function loadDraft(id: 'new'): NewDraft | null
export function loadDraft(id: number): SessionDraft | null
export function loadDraft(id: number | 'new'): Draft | null
export function loadDraft(id: number | 'new'): Draft | null {
  return valid(id, readJson<unknown>(keyOf(id), null))
}

/** An empty draft is no draft: saving nothing removes the key. */
export function saveDraft(id: 'new', value: { prompt: string; title: string }): void
export function saveDraft(id: number, value: string): void
export function saveDraft(id: number | 'new', value: string | { prompt: string; title: string }): void {
  if (typeof value === 'string') {
    if (!value) return clearDraft(id)
    writeJson(keyOf(id), { text: cap(value), at: Date.now() })
    return
  }
  if (!value.prompt && !value.title) return clearDraft(id)
  writeJson(keyOf(id), { prompt: cap(value.prompt), title: cap(value.title), at: Date.now() })
}

export function clearDraft(id: number | 'new'): void {
  removeKey(keyOf(id))
}

export function hasDraft(id: number): boolean {
  return loadDraft(id) !== null
}

/** Drops drafts older than 30 days, and any `wm.draft.*` value that is not a
 *  draft. Run once on app start. */
export function pruneDrafts(now: number = Date.now()): void {
  for (const key of keysWithPrefix(PREFIX)) {
    const suffix = key.slice(PREFIX.length)
    const id: number | 'new' | null = suffix === 'new' ? 'new' : /^\d+$/.test(suffix) ? Number(suffix) : null
    const draft = id === null ? null : loadDraft(id)
    if (draft === null || now - draft.at > MAX_AGE_MS) removeKey(key)
  }
}
