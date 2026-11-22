import { createContext, useContext } from 'react'
import type * as React from 'react'

import type { SessionRow } from '@/api/sessions'
import type { SessionSocket } from '@/lib/sessionSocket'

/** What the composer hands the parts mounted in its slots (chips, todo bar,
 *  autocomplete, attachments, tools), so each lane fills its own file and
 *  none edits ControlStrip.
 *
 *  - `writer`: this tab holds the keyboard claim; `dialog`: a dialog is open
 *    (the box is off); `offline`: the Mac is unreachable.
 *  - `features`: the machine's agent is 0.4.0 or later (spec 2.3) - without
 *    it the live mode switch, attachments and suggestions stay hidden.
 *  - `text` / `setText`: the box's text. `insertAtCaret` puts text where the
 *    caret is (or over the selection) and leaves the caret after it.
 *  - `note`: says one line in the composer's outcome note (as a refused send
 *    does).
 *  - `onSent`: called after every message the agent acked as sent; answers
 *    its own unsubscribe.
 *  - `commandGate`: the `/` list registers its check of a message about to be
 *    sent (see `CommandVerdict`); answers its own unregister. */
export type ComposerApi = {
  session: SessionRow
  socket: SessionSocket
  writer: boolean
  dialog: boolean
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
