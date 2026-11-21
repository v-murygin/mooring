// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/tools/PermissionFooter.tsx (MIT)
// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/tools/views/InlineQuestionForm.tsx (MIT)

import { useEffect, useId, useRef, useState } from 'react'
import { Check } from 'lucide-react'

import { ApiError } from '@/api/client'
import { answer, reopenAnswer, type SessionDetail } from '@/api/sessions'
import { Field } from '@/components/Field'
import { Notice } from '@/components/Notice'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import type { ClaimState, SessionSocket } from '@/lib/sessionSocket'
import { cn } from '@/lib/utils'

const NOT_OPEN = 'This question is no longer open'
const CHANGED = 'The dialog on screen changed - answer in the terminal'
const NOT_SENT = 'Not sent - press again'
const TEXT_NOT_SENT = 'The text was not sent - type it in the terminal'
const NOT_REOPENED = 'Not sent, and the question is gone - answer in the terminal'
const OTHER_TAB = 'Another tab is typing'

type Note = { tone: 'bad' | 'warn' | 'idle'; text: string }

/** The same buttons as Telegram for the session's one open dialog (spec 12).
 *
 *  A press takes the writer claim first, when it is free: a press that could
 *  not type its keys would still consume the question. While another tab holds
 *  the claim a note says so, and the buttons stay on: the `taken` flag can be
 *  stale (the relay never says when the other tab let go), and a refused claim
 *  consumes nothing. Then it consumes the question in core - the
 *  compare-and-set that makes a double tap or a press losing to Telegram "no
 *  longer open" - and only then types core's keys, as ONE acked frame carrying
 *  `expect`: the agent types them only while that label is on screen, because a
 *  Claude Code update or a dialog variant could otherwise make the digit answer
 *  a different option than the label pressed. When the keys cannot be delivered
 *  the question is reopened in core, so it is still answerable: the dialog is
 *  still open on the Mac.
 *
 *  "Other..." asks for the text first; its keys only select the free-text
 *  option, and the text and Enter follow as two plain frames only after the
 *  agent acked the selection.
 *
 *  Drawn as Happy's permission footer: a column of quiet buttons, full width
 *  on a phone and right-aligned at their own width from md. The pressed one
 *  is marked (`data-picked`, a check) and the others dim, while the press is
 *  in flight and, once it was sent, until the next question replaces this
 *  one; a press that did not go through takes the mark back, because nothing
 *  was answered. */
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
  // The choice of the press in flight, or of the one that was sent.
  const [picked, setPicked] = useState<string | null>(null)
  const [online, setOnline] = useState(true)
  const [claim, setClaim] = useState<ClaimState>({ writer: false, taken: false })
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
    setPicked(null)
  }

  useEffect(() => {
    const offs = [socket.onAgent(setOnline), socket.onClaim(setClaim)]
    return () => { for (const off of offs) off() }
  }, [socket])

  async function deliver(choice: string, label: string, text?: string) {
    if (inFlight.current || !marker) return
    inFlight.current = true
    setBusy(true)
    setNote(null)
    setPicked(choice)
    let sent = false
    const { id, generation } = session
    const markerId = marker.id
    try {
      // Refused: another tab holds the keyboard, and the claim state now says
      // so beside the buttons. Nothing was consumed.
      if (!(await socket.claim())) return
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
          sent = true
          setNote({ tone: 'idle', text: `${text ?? label} - sent` })
          setOtherOpen(false)
          setOtherText('')
        }
        return
      }
      // `reopened: false`: the session moved on, so there is nothing to press
      // again - the dialog may still be open on the Mac.
      let reopened = false
      try {
        reopened = (await reopenAnswer(id, markerId, generation)).reopened === true
      } catch {
        reopened = false
      }
      if (reopened) setNote({ tone: 'warn', text: result === 'dialog_changed' ? CHANGED : NOT_SENT })
      else setNote({ tone: 'bad', text: NOT_REOPENED })
    } finally {
      inFlight.current = false
      setBusy(false)
      if (!sent) setPicked(null)
      onAnswered()
    }
  }

  if (offer.buttons.length === 0 && !note) return null
  const disabled = busy || !online

  return (
    <div className="flex flex-col gap-3">
      {offer.buttons.length > 0 && (
        // A column: full width on a phone, where a thumb wants a whole row
        // per answer; right-aligned at the buttons' own width from md, as
        // Happy lays its footer out on a tablet.
        <div className="flex flex-col gap-2 md:items-end">
          {offer.buttons.map((button, index) => {
            const isPicked = picked === button.choice
            return (
              <Button
                key={button.choice}
                variant="quiet"
                disabled={disabled}
                data-picked={isPicked || undefined}
                aria-expanded={button.choice === 'other' ? otherOpen : undefined}
                className={cn(
                  // On the raised answer card the hover is the plane below it,
                  // as the picked fill is: `--well` is raised's own value in dark.
                  'w-full justify-start gap-3 px-3 text-left hover:bg-card md:w-auto md:max-w-full',
                  isPicked && 'bg-card disabled:opacity-100',
                  picked !== null && !isPicked && 'opacity-50',
                )}
                onClick={() => {
                  if (button.choice === 'other') setOtherOpen(true)
                  else void deliver(button.choice, button.label)
                }}
              >
                {/* The position a thumb counts by, as the dialog numbers it on
                    screen. Decoration: the button's name is its label alone. */}
                {button.choice !== 'other' && index < 9 && (
                  <span
                    aria-hidden="true"
                    className={cn(
                      'num inline-flex size-6 shrink-0 items-center justify-center rounded-sm text-caption text-muted-foreground',
                      isPicked ? 'bg-raised' : 'bg-card',
                    )}
                  >
                    {index + 1}
                  </span>
                )}
                <span className="min-w-0 break-words">{button.label}</span>
                {isPicked && <Check aria-hidden="true" strokeWidth={1.75} className="ml-auto shrink-0" />}
              </Button>
            )
          })}
        </div>
      )}
      {claim.taken && offer.buttons.length > 0 && (
        <p className="text-meta text-muted-foreground">{OTHER_TAB}</p>
      )}
      {otherOpen && offer.buttons.length > 0 && (
        <form
          className="flex flex-wrap items-end gap-3"
          onSubmit={(e) => {
            e.preventDefault()
            if (otherText.trim()) void deliver('other', 'Other', otherText)
          }}
        >
          <div className="min-w-0 flex-1 basis-48">
            <Field label="Your answer" htmlFor={otherId}>
              <Input
                id={otherId}
                value={otherText}
                autoFocus
                className="bg-surface"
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
