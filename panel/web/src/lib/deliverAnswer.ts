import { ApiError } from '@/api/client'
import { reopenAnswer } from '@/api/sessions'
import type { SessionSocket } from '@/lib/sessionSocket'

export const NOT_OPEN = 'This question is no longer open'
export const CHANGED = 'The dialog on screen changed - answer in the terminal'
export const NOT_SENT = 'Not sent - press again'
export const NOT_REOPENED = 'Not sent, and the question is gone - answer in the terminal'

export type Note = { tone: 'bad' | 'warn' | 'idle'; text: string }

/** `sent`: the agent acked the keys. Otherwise the note to show, or none when the
 *  claim was refused (the claim state beside the controls says so; nothing was consumed). */
export type Delivery = { sent: true } | { sent: false; note: Note | null }

/** The flow every dialog answer shares: take the writer claim when it is free, consume
 *  the question in core with `request` (the compare-and-set), then type core's keys as ONE
 *  acked frame with `expect`. Undelivered keys reopen the question. */
export async function deliverAnswer(
  socket: SessionSocket,
  session: { id: number; generation: number },
  markerId: number,
  request: () => Promise<{ keys: string; expect: string }>,
): Promise<Delivery> {
  const { id, generation } = session
  if (!(await socket.claim())) return { sent: false, note: null }
  let reply: { keys: string; expect: string }
  try {
    reply = await request()
  } catch (err) {
    if (err instanceof ApiError && err.status === 409) {
      return { sent: false, note: { tone: 'bad', text: err.detail || NOT_OPEN } }
    }
    return {
      sent: false,
      note: { tone: 'bad', text: err instanceof Error ? err.message : 'core did not answer' },
    }
  }
  const result = await socket.sendAnswerKeys(reply.keys, reply.expect)
  if (result === 'sent') return { sent: true }
  // `reopened: false`: the session moved on, so there is nothing to press
  // again - the dialog may still be open on the Mac.
  let reopened = false
  try {
    reopened = (await reopenAnswer(id, markerId, generation)).reopened === true
  } catch {
    reopened = false
  }
  if (reopened) {
    return { sent: false, note: { tone: 'warn', text: result === 'dialog_changed' ? CHANGED : NOT_SENT } }
  }
  return { sent: false, note: { tone: 'bad', text: NOT_REOPENED } }
}
