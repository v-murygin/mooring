import { createContext, useContext } from 'react'
import type * as React from 'react'

import type { Machine } from '@/api/machines'
import type { SessionRow } from '@/api/sessions'
import type { SessionSocket } from '@/lib/sessionSocket'

/** What the composer hands the parts mounted in its slots (chips, todo bar, autocomplete,
 *  attachments, tools). `features`: the agent is 0.4.0 or later. `machine`: the session's
 *  Mac, with its models and accounts (null until it is read). `insertAtCaret` replaces
 *  the selection and leaves the caret after it. `onSent` and `commandGate` answer their
 *  own unsubscribe. */
export type ComposerApi = {
  session: SessionRow
  machine: Machine | null
  socket: SessionSocket
  offline: boolean
  features: boolean
  text: string
  setText(t: string): void
  insertAtCaret(t: string): void
  textareaRef: React.RefObject<HTMLTextAreaElement | null>
  note(message: string): void
  onSent(listener: () => void): () => void
  commandGate(gate: (message: string) => CommandVerdict): () => void
}

/** What the `/` list makes of a message about to be sent: `send` it, or not
 *  send it because the box now holds the list's highlighted command
 *  (`completed`), or because it is a lone `/word` that names no command
 *  (`refused`); or `loading`: the command list has not answered, so the word
 *  cannot be told from a command yet. */
export type CommandVerdict = 'send' | 'completed' | 'refused' | 'loading'

export const ComposerContext = createContext<ComposerApi | null>(null)

export function useComposer(): ComposerApi {
  const api = useContext(ComposerContext)
  if (api === null) throw new Error('useComposer outside the composer')
  return api
}
