import { createContext, createElement, useCallback, useContext, useState, type ReactNode } from 'react'

import type { ChatFacts, ChatItem, ItemStore, Todo } from '@/chat/items'

export type { Todo } from '@/chat/items'

/** Live facts of the chat: what the session is doing now, where the row in core still
 *  says how it was launched. Nothing here is stored. */
export type LiveFacts = {
  /** The model the agent reports. */
  model: string | null
  /** The tokens in the agent's context, as the agent counts them; null after a compaction
   *  until the next answer. */
  contextTokens: number | null
  /** The newest todo list, or null when none was seen. */
  todos: Todo[] | null
  /** The items that carry an approval request, by request id: what the answer card shows of
   *  what it approves. Empty when no chat is open. */
  requests: Record<string, ChatItem>
  /** The conversation has at least one item. */
  hasChat: boolean
}

/** A list with something left to do: what the todo bar is shown for. */
export const hasOpenTodos = (todos: Todo[] | null): boolean =>
  todos !== null && todos.some((t) => t.status !== 'completed')

export const NO_FACTS: LiveFacts = { model: null, contextTokens: null, todos: null, requests: {}, hasChat: false }

/** The live facts: the todos of the newest `todo` item without a parent (a subagent's own
 *  list is not the session's), the model and the context from the facts the agent sends
 *  beside the items, and the items that wait on an approval. */
export function deriveLive(store: ItemStore, facts: ChatFacts | null): LiveFacts {
  const todo = store.newestTop('todo')
  return {
    model: facts?.model ?? null,
    contextTokens: facts?.context_tokens ?? null,
    todos: todo?.kind === 'todo' ? todo.todos : null,
    requests: store.requests(),
    hasChat: store.size > 0,
  }
}

export const LiveFactsContext = createContext<LiveFacts>(NO_FACTS)

/** How the chat view hands its facts up to the provider; a no-op outside one. */
const PublishContext = createContext<(facts: LiveFacts) => void>(() => {})

export function useLiveFacts(): LiveFacts {
  return useContext(LiveFactsContext)
}

export function usePublishLiveFacts(): (facts: LiveFacts) => void {
  return useContext(PublishContext)
}

function same(a: LiveFacts, b: LiveFacts): boolean {
  return a.model === b.model && a.contextTokens === b.contextTokens && a.hasChat === b.hasChat
    && (a.todos === b.todos || JSON.stringify(a.todos) === JSON.stringify(b.todos))
    && sameRequests(a.requests, b.requests)
}

// An item the store did not change keeps its object, so the identity says it is the same.
function sameRequests(a: LiveFacts['requests'], b: LiveFacts['requests']): boolean {
  const keys = Object.keys(a)
  return keys.length === Object.keys(b).length && keys.every((key) => a[key] === b[key])
}

/** Holds one screen's live facts. The chat view publishes into it and the
 *  composer reads from it - siblings under the Session frame, so the facts
 *  live above both. A publish equal to what is held changes nothing, so a
 *  chat frame that moves no fact re-renders no reader. */
export function LiveFactsProvider({ children }: { children: ReactNode }) {
  const [facts, setFacts] = useState<LiveFacts>(NO_FACTS)
  const publish = useCallback((next: LiveFacts) => {
    setFacts((was) => (same(was, next) ? was : next))
  }, [])
  return createElement(
    PublishContext.Provider, { value: publish },
    createElement(LiveFactsContext.Provider, { value: facts }, children),
  )
}
