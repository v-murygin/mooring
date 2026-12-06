import { createContext } from 'react'

import type { ChatItem, ItemStore, SubagentItem, ToolItem } from './items'

/** One subagent run as the run sheet draws it: its `subagent` item and the items inside it. */
export type Run = { item: SubagentItem; children: ChatItem[] }

/** A step of a run: a tool it called or a subagent it started (Happy's TaskView). */
export type Step = ToolItem | SubagentItem

export function stepsOf(children: ChatItem[]): Step[] {
  return children.filter((item): item is Step => item.kind === 'tool' || item.kind === 'subagent')
}

/** The run of the subagent item `id`, at any depth: a subagent's own subagents hold runs
 *  too. Looked up on every draw, so an open sheet follows the run as it grows. */
export function findRun(store: ItemStore, id: string): Run | null {
  const item = store.get(id)
  return item?.kind === 'subagent' ? { item, children: store.children(id) } : null
}

/** The chat's items, for a row that draws what is inside it: a subagent's steps. Null
 *  outside a chat, where a row draws none. The store changes in place and keeps its object,
 *  so a row reads fresh children only because the chat draws every row again: a row put in
 *  `React.memo` needs its children, or the store's version, as a prop. */
export const ItemsContext = createContext<ItemStore | null>(null)

/** Opens a run in the chat's run sheet; null outside a chat, where a run cannot open. */
export const RunContext = createContext<((id: string) => void) | null>(null)
