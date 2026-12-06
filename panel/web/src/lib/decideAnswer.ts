import { ApiError } from '@/api/client'
import { reopenAnswer, type Answered } from '@/api/sessions'
import type { Answers, SessionSocket } from '@/lib/sessionSocket'

export const NOT_OPEN = 'This question is no longer open'
export const NOT_SENT = 'Not sent - press again'
export const NOT_CONFIRMED = 'Not confirmed - check the chat, then press again'
export const STALE = 'The agent no longer waits for this answer'
export const OFFLINE = 'Not sent - the Mac is offline. Press again when it is back'
export const NOT_REOPENED = 'Not sent, and the question is gone'
export const NOT_CONFIRMED_GONE = 'Not confirmed - check the chat'

export type Note = { tone: 'bad' | 'warn' | 'idle'; text: string }

/** `sent`: the agent acked the answer. Otherwise the note to show. */
export type Delivery = { sent: true } | { sent: false; note: Note }

/** What the agent is told: core's decision, or the whole answer of a question. */
function outcomeOf(answered: Answered): string | Answers {
  return 'decision' in answered ? answered.decision : answered.answers
}

/** What a refusal of the agent says; a reason it has no word for reads as not sent. A
 *  `not_confirmed` (no ack in time, or the socket dropped) may still have arrived. */
function refusal(reason: string | undefined): string {
  if (reason === 'stale') return STALE
  if (reason === 'offline') return OFFLINE
  if (reason === 'not_confirmed') return NOT_CONFIRMED
  return NOT_SENT
}

/** The flow every answer shares: consume the question in core with `request` (the
 *  compare-and-set, which returns the agent's request id and what to answer it), then
 *  decide that request over the socket as ONE acked frame. An answer the agent did not take
 *  reopens the question, so it can be given again. */
export async function decideAnswer(
  socket: SessionSocket,
  session: { id: number; generation: number },
  markerId: number,
  request: () => Promise<Answered>,
): Promise<Delivery> {
  let answered: Answered
  try {
    answered = await request()
  } catch (err) {
    if (err instanceof ApiError && err.status === 409) {
      return { sent: false, note: { tone: 'bad', text: err.detail || NOT_OPEN } }
    }
    return {
      sent: false,
      note: { tone: 'bad', text: err instanceof Error ? err.message : 'core did not answer' },
    }
  }
  const ack = await socket.decide(answered.request_id, outcomeOf(answered))
  if (ack.ok) return { sent: true }
  // `reopened: false`: the session moved on, so there is nothing to press again.
  let reopened = false
  try {
    reopened = (await reopenAnswer(session.id, markerId, session.generation)).reopened === true
  } catch {
    reopened = false
  }
  if (reopened) return { sent: false, note: { tone: 'warn', text: refusal(ack.reason) } }
  // An answer that may have arrived is not "not sent", reopened or not.
  const text = ack.reason === 'not_confirmed' ? NOT_CONFIRMED_GONE : NOT_REOPENED
  return { sent: false, note: { tone: 'bad', text } }
}
