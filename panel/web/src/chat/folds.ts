import { createContext } from 'react'

/** Which chat folds are open, by fold id, for one session's chat. `ChatView` holds it,
 *  so a fold keeps its state when the virtualizer unmounts its row and draws it again,
 *  and "Collapse all" closes every fold at once. `onToggle` hears only a change: a fold
 *  set to the state it already has, as its own `toggle` event after a draw, is none. */
export class FoldStore {
  private readonly open = new Set<string>()
  private readonly listeners = new Set<() => void>()
  private readonly toggles = new Set<() => void>()

  isOpen = (id: string): boolean => this.open.has(id)

  anyOpen = (): boolean => this.open.size > 0

  set(id: string, open: boolean): void {
    if (open === this.open.has(id)) return
    if (open) this.open.add(id)
    else this.open.delete(id)
    // Before the draw: the chat lets go of the end before the row grows.
    for (const cb of this.toggles) cb()
    this.emit()
  }

  collapseAll(): void {
    if (this.open.size === 0) return
    this.open.clear()
    this.emit()
  }

  subscribe = (cb: () => void): (() => void) => {
    this.listeners.add(cb)
    return () => { this.listeners.delete(cb) }
  }

  /** The reader opened or closed one fold. */
  onToggle(cb: () => void): () => void {
    this.toggles.add(cb)
    return () => { this.toggles.delete(cb) }
  }

  private emit(): void {
    for (const cb of this.listeners) cb()
  }
}

/** The chat's fold store; without one (a fold outside the chat), each fold keeps its own state. */
export const FoldContext = createContext<FoldStore | null>(null)
