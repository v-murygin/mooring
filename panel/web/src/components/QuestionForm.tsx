import { useEffect, useId, useRef, useState } from 'react'

import { answerQuestions, type AnswerQuestion, type QuestionAnswer, type SessionDetail } from '@/api/sessions'
import { Notice } from '@/components/Notice'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { deliverAnswer, type Note } from '@/lib/deliverAnswer'
import type { ClaimState, SessionSocket } from '@/lib/sessionSocket'
import { cn } from '@/lib/utils'

const OTHER_TAB = 'Another tab is typing'
/** Core's cap on the free text. */
const MAX_OTHER = 1000

/** What is picked for one question. The text is kept when Other is left, so
 *  going back and forth loses nothing; it is sent only while Other is on. */
interface Draft {
  picks: number[]
  otherOn: boolean
  other: string
}

const EMPTY: Draft = { picks: [], otherOn: false, other: '' }

/** One line: core refuses a control character, and a text input holds no newline
 *  but a paste can carry a tab or a control byte. */
function oneLine(text: string): string {
  return Array.from(text)
    .filter((c) => {
      const n = c.codePointAt(0) ?? 0
      return n > 0x1f && (n < 0x7f || n > 0x9f)
    })
    .join('')
}

function isAnswered(q: AnswerQuestion, d: Draft): boolean {
  const other = d.otherOn && d.other.trim() !== ''
  return q.multi ? d.picks.length > 0 || other : d.otherOn ? other : d.picks.length === 1
}

function toAnswer(q: AnswerQuestion, d: Draft): QuestionAnswer {
  const other = d.otherOn ? d.other.trim() : ''
  const picks = [...d.picks].sort((a, b) => a - b)
  if (q.multi) return other ? { picks, other } : { picks }
  return other ? { picks: [], other } : { picks }
}

/** The review line: option labels joined with ", ", the free text in quotes. */
function summary(q: AnswerQuestion, d: Draft): string {
  const parts = [...d.picks].sort((a, b) => a - b).map((i) => q.options[i] ?? '')
  if (d.otherOn && d.other.trim()) {
    if (!q.multi) return `"${d.other.trim()}"`
    parts.push(`"${d.other.trim()}"`)
  }
  return parts.join(', ')
}

/** The answer to a dialog with several questions or a multi-select one, one question at
 *  a time as Claude's own dialog asks it, then a review. Submitting consumes the question
 *  in core and types core's keys through the same flow as the buttons; the free text is
 *  already inside those keys. */
export function QuestionForm({ socket, detail, onAnswered }: {
  socket: SessionSocket
  detail: SessionDetail
  onAnswered: () => void
}) {
  const { session, answer: offer } = detail
  const marker = session.markers[0]
  const questions = offer.questions
  const [drafts, setDrafts] = useState<Draft[]>([])
  const [step, setStep] = useState(0)
  const [busy, setBusy] = useState(false)
  // The state flag disables the controls; this ref stops a second submit landing
  // before React has re-rendered them disabled.
  const inFlight = useRef(false)
  const [note, setNote] = useState<Note | null>(null)
  const [sent, setSent] = useState(false)
  const [online, setOnline] = useState(true)
  const [claim, setClaim] = useState<ClaimState>({ writer: false, taken: false })
  const stepRef = useRef<HTMLDivElement>(null)
  const otherRef = useRef<HTMLInputElement>(null)
  const name = useId()

  // A new question starts clean; the outcome of the last one stays on screen
  // until then, as AnswerButtons keeps its note.
  const [formFor, setFormFor] = useState(marker?.id)
  if (marker && marker.id !== formFor) {
    setFormFor(marker.id)
    setDrafts([])
    setStep(0)
    setNote(null)
    setSent(false)
  }

  useEffect(() => {
    const offs = [socket.onAgent(setOnline), socket.onClaim(setClaim)]
    return () => { for (const off of offs) off() }
  }, [socket])

  // A step change moves focus onto the step, so a screen reader reads it.
  const mounted = useRef(false)
  useEffect(() => {
    if (mounted.current) stepRef.current?.focus()
    mounted.current = true
  }, [step])

  const showForm = !!questions && questions.length > 0 && !sent
  if (!showForm) return note ? <Notice tone={note.tone}>{note.text}</Notice> : null

  const total = questions.length
  const review = step >= total
  const disabled = busy || !online
  const draftOf = (i: number): Draft => drafts[i] ?? EMPTY
  const patch = (i: number, change: Partial<Draft>) =>
    setDrafts((all) => {
      const next = [...all]
      while (next.length < total) next.push(EMPTY)
      next[i] = { ...(all[i] ?? EMPTY), ...change }
      return next
    })

  async function submit() {
    if (inFlight.current || !marker || !questions) return
    inFlight.current = true
    setBusy(true)
    setNote(null)
    const { id, generation } = session
    const markerId = marker.id
    const answers = questions.map((q, i) => toAnswer(q, draftOf(i)))
    try {
      const out = await deliverAnswer(socket, session, markerId, () => answerQuestions(id, {
        marker_id: markerId, generation, answers,
      }))
      if (out.sent) {
        setSent(true)
        setNote({ tone: 'idle', text: 'Answered - sent' })
      } else if (out.note) {
        setNote(out.note)
      }
    } finally {
      inFlight.current = false
      setBusy(false)
      onAnswered()
    }
  }

  const stepClass = 'flex flex-col gap-3 outline-none'
  const rowClass = cn(
    'flex min-h-11 cursor-pointer items-center gap-3 rounded-md border border-input px-3 py-2 text-body',
    'hover:bg-card has-[:checked]:bg-card has-[:disabled]:cursor-default has-[:disabled]:opacity-50',
    'has-[:focus-visible]:ring-2 has-[:focus-visible]:ring-ring',
  )
  const inputClass = 'size-4 shrink-0 accent-primary'

  let body
  if (review) {
    body = (
      <form
        key="review"
        className="flex flex-col gap-3"
        onSubmit={(e) => { e.preventDefault(); void submit() }}
      >
        <div ref={stepRef} tabIndex={-1} className={stepClass}>
          <p className="text-meta font-semibold text-muted-foreground">Review your answers</p>
          <ol className="flex flex-col gap-2">
            {questions.map((q, i) => (
              <li key={i} className="flex min-w-0 flex-col gap-0.5">
                <span className="break-words text-meta text-muted-foreground">{q.text}</span>
                <span className="break-words text-body">{summary(q, draftOf(i))}</span>
              </li>
            ))}
          </ol>
        </div>
        <div className="flex gap-2 md:justify-end">
          <Button type="button" variant="outline" className="flex-1 md:flex-none" disabled={disabled}
            onClick={() => setStep(total - 1)}>
            Back
          </Button>
          <Button type="submit" className="flex-1 md:flex-none" disabled={disabled}>Submit</Button>
        </div>
      </form>
    )
  } else {
    const q = questions[step]
    const d = draftOf(step)
    const kind = q.multi ? 'checkbox' : 'radio'
    const otherChecked = d.otherOn
    body = (
      <form
        key={step}
        className="flex flex-col gap-3"
        onSubmit={(e) => {
          e.preventDefault()
          if (isAnswered(q, d) && !disabled) setStep(step + 1)
        }}
      >
        <div ref={stepRef} tabIndex={-1} className={stepClass}>
          {total > 1 && (
            <p className="text-meta font-semibold text-muted-foreground">Question {step + 1} of {total}</p>
          )}
          <fieldset className="flex min-w-0 flex-col gap-2" disabled={disabled}>
            <legend className="mb-2 whitespace-pre-wrap break-words text-body">{q.text}</legend>
            {q.options.map((option, i) => (
              <label key={i} className={rowClass}>
                <input
                  type={kind}
                  name={`${name}-${step}`}
                  className={inputClass}
                  checked={d.picks.includes(i)}
                  onChange={() => {
                    if (q.multi) {
                      patch(step, {
                        picks: d.picks.includes(i) ? d.picks.filter((p) => p !== i) : [...d.picks, i],
                      })
                    } else {
                      patch(step, { picks: [i], otherOn: false })
                    }
                  }}
                />
                <span className="min-w-0 break-words">{option}</span>
              </label>
            ))}
            <div className={cn(rowClass, 'flex-wrap')}>
              <label className="flex cursor-pointer items-center gap-3 has-[:disabled]:cursor-default">
                <input
                  type={kind}
                  name={`${name}-${step}`}
                  className={inputClass}
                  checked={otherChecked}
                  onChange={() => {
                    if (q.multi) patch(step, { otherOn: !otherChecked })
                    else patch(step, { picks: [], otherOn: true })
                    otherRef.current?.focus()
                  }}
                />
                <span>Other</span>
              </label>
              <Input
                ref={otherRef}
                aria-label="Other answer"
                value={d.other}
                maxLength={MAX_OTHER}
                className="min-w-0 flex-1 basis-40 bg-surface"
                onChange={(e) => {
                  const other = oneLine(e.target.value)
                  patch(step, q.multi ? { other, otherOn: true } : { other, otherOn: true, picks: [] })
                }}
              />
            </div>
          </fieldset>
        </div>
        <div className="flex gap-2 md:justify-end">
          <Button type="button" variant="outline" className="flex-1 md:flex-none"
            disabled={disabled || step === 0} onClick={() => setStep(step - 1)}>
            Back
          </Button>
          <Button type="submit" className="flex-1 md:flex-none" disabled={disabled || !isAnswered(q, d)}>
            {step === total - 1 ? 'Review' : 'Next'}
          </Button>
        </div>
      </form>
    )
  }

  return (
    <div className="flex flex-col gap-3">
      {body}
      {claim.taken && <p className="text-meta text-muted-foreground">{OTHER_TAB}</p>}
      {note && <Notice tone={note.tone}>{note.text}</Notice>}
    </div>
  )
}
