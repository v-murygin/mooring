import { ItemStore, OPS, type ChatFacts, type ItemUpdate } from '@/chat/items'
import type { ChatFrame } from '@/lib/sessionSocket'

const isRecord = (value: unknown): value is Record<string, unknown> =>
  typeof value === 'object' && value !== null && !Array.isArray(value)

/** An update the store can take: a known `op`, a string `id`, and text on a `delta`. The
 *  store itself ignores the fields that are not of the item's kind. */
function isUpdate(value: unknown): value is ItemUpdate {
  if (!isRecord(value) || typeof value.id !== 'string') return false
  if (!(OPS as readonly unknown[]).includes(value.op)) return false
  return value.op !== 'delta' || typeof value.text === 'string'
}

/** One chat stream as the browser keeps it: the items in an `ItemStore`, the facts beside
 *  them, the last `since` a frame carried, and whether the replay of the attach is done.
 *
 *  A `chat` frame comes verbatim from the agent through the relay, so it is checked here: a
 *  malformed update is dropped, the rest of its frame is taken. Updates merge by item id,
 *  so an item sent live and again in a replay is one item. A frame with `reset` replaces all
 *  the stream holds: the items and facts go before its own are taken. `since` is opaque: the
 *  browser only sends it back in `chat-resume`. */
export class ChatStream {
  readonly store = new ItemStore()
  facts: ChatFacts | null = null
  loaded = false
  #since: Record<string, number> = {}

  push(frame: ChatFrame): void {
    if (frame.reset === true) {
      this.store.clear()
      this.facts = null
    }
    if (Array.isArray(frame.items)) this.store.apply(frame.items.filter(isUpdate))
    if (isRecord(frame.facts)) this.facts = { ...this.facts, ...frame.facts }
    if (isRecord(frame.since)) this.#since = frame.since as Record<string, number>
    if (frame.replay_done === true) this.loaded = true
  }

  since(): Record<string, number> {
    return this.#since
  }
}
