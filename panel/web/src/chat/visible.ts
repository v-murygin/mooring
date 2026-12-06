import type { ChatItem } from './items'

/** Whether a row draws the item: an attachment notice is context the agent hands the model
 *  on every turn, not conversation, so only in debug; an empty thinking item is a redacted
 *  one, with nothing to show. */
function visible(item: ChatItem, debug: boolean): boolean {
  if (item.kind === 'notice') return debug || item.notice_kind !== 'attachment'
  if (item.kind === 'thinking') return item.text !== ''
  return true
}

const divider = (item: ChatItem | undefined): string | null =>
  item?.kind === 'notice' && item.notice_kind === 'divider' ? item.text : null

/** Items as the chat and the run sheet draw them. The same divider twice in a row is one. */
export function shown(items: ChatItem[], debug: boolean): ChatItem[] {
  const out: ChatItem[] = []
  for (const item of items) {
    if (!visible(item, debug)) continue
    const text = divider(item)
    if (text !== null && divider(out.at(-1)) === text) continue
    out.push(item)
  }
  return out
}
