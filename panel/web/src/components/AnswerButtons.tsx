import { useEffect, useId, useRef, useState } from 'react'

import { ApiError } from '@/api/client'
import { answer, reopenAnswer, type SessionDetail } from '@/api/sessions'
import { Field } from '@/components/Field'
import { Notice } from '@/components/Notice'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import type { SessionSocket } from '@/lib/sessionSocket'

const NOT_OPEN = 'This question is no longer open'
const CHANGED = 'The dialog on screen changed - answer in the terminal'
const NOT_SENT = 'Not sent - claim the keyboard and press again'
const TEXT_NOT_SENT = 'The text was not sent - type it in the terminal'
const NOT_REOPENED = 'Not sent, and the question could not be reopened - answer in the terminal'

type Note = { tone: 'bad' | 'warn' | 'idle'; text: string }

/** The same buttons as Telegram for the session's one open dialog (spec 12).
 *
 *  A press consumes the question in core first - the compare-and-set that
 *  makes a double tap or a press losing to Telegram "no longer open" - and
 *  only then types core's keys, as ONE acked frame carrying `expect`: the agent
 *  types them only while that label is on screen, because a Claude Code update
 *  or a dialog variant could otherwise make the digit answer a different option
 *  than the label pressed. When the keys cannot be delivered the question is
 *  reopened in core, so it is still answerable: the dialog is still open on the
 *  Mac.
 *
 *  "Other..." asks for the text first; its keys only select the free-text
 *  option, and the text and Enter follow as two plain frames only after the
 *  agent acked the selection. */
export function AnswerButtons({ socket, detail, onAnswered }: {
  socket: SessionSocket
  detail: SessionDetail
  onAnswered: () => void
}) {
  const { session, answer: offer } = detail
  const marker = session.markers[0]
  const [busy, setBusy] = useState(false)
  // The state flag disables the buttons; this ref is what stops a second click
  // landing before React has re-rendered them disabled.
  const inFlight = useRef(false)
  const [note, setNote] = useState<Note | null>(null)
  const [otherOpen, setOtherOpen] = useState(false)
  const [otherText, setOtherText] = useState('')
  const [online, setOnline] = useState(true)
  const otherId = useId()

  // A new question starts clean; the outcome of the last one stays on screen
  // until then, so "sent" or "no longer open" is still readable after the
  // refetch that follows every press.
  const [noteFor, setNoteFor] = useState(marker?.id)
  if (marker && marker.id !== noteFor) {
    setNoteFor(marker.id)
    setNote(null)
    setOtherOpen(false)
    setOtherText('')
  }

  useEffect(() => socket.onAgent(setOnline), [socket])

  async function deliver(choice: string, label: string, text?: string) {
    if (inFlight.current || !marker) return
    inFlight.current = true
    setBusy(true)
    setNote(null)
    const { id, generation } = session
    const markerId = marker.id
    try {
      let reply: { keys: string; expect: string }
      try {
        reply = await answer(id, {
          marker_id: markerId, choice, generation, ...(text === undefined ? {} : { text }),
        })
      } catch (err) {
        if (err instanceof ApiError && err.status === 409) {
          setNote({ tone: 'bad', text: err.detail || NOT_OPEN })
        } else {
          setNote({ tone: 'bad', text: err instanceof Error ? err.message : 'core did not answer' })
        }
        return
      }
      const result = await socket.sendAnswerKeys(reply.keys, reply.expect)
      if (result === 'sent') {
        if (text !== undefined && !(socket.sendKeys(text) && socket.sendKeys('\r'))) {
          setNote({ tone: 'warn', text: TEXT_NOT_SENT })
        } else {
          setNote({ tone: 'idle', text: `${text ?? label} - sent` })
          setOtherOpen(false)
          setOtherText('')
        }
        return
      }
      try {
        await reopenAnswer(id, markerId, generation)
        setNote({ tone: 'warn', text: result === 'dialog_changed' ? CHANGED : NOT_SENT })
      } catch {
        setNote({ tone: 'bad', text: NOT_REOPENED })
      }
    } finally {
      inFlight.current = false
      setBusy(false)
      onAnswered()
    }
  }

  if (offer.buttons.length === 0 && !note) return null
  const disabled = busy || !online

  return (
    <div className="space-y-3">
      {offer.buttons.length > 0 && (
        <div className="flex flex-wrap gap-3">
          {offer.buttons.map((button) => (
            <Button
              key={button.choice}
              variant="outline"
              disabled={disabled}
              aria-expanded={button.choice === 'other' ? otherOpen : undefined}
              onClick={() => {
                if (button.choice === 'other') setOtherOpen(true)
                else void deliver(button.choice, button.label)
              }}
            >
              {button.label}
            </Button>
          ))}
        </div>
      )}
      {otherOpen && offer.buttons.length > 0 && (
        <form
          className="flex flex-wrap items-end gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            if (otherText.trim()) void deliver('other', 'Other', otherText)
          }}
        >
          <div className="min-w-0 flex-1">
            <Field label="Your answer" htmlFor={otherId}>
              <Input
                id={otherId}
                value={otherText}
                autoFocus
                onChange={(e) => setOtherText(e.target.value)}
              />
            </Field>
          </div>
          <Button type="submit" disabled={disabled || !otherText.trim()}>Send answer</Button>
        </form>
      )}
      {note && <Notice tone={note.tone}>{note.text}</Notice>}
    </div>
  )
}
