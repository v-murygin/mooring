import { useEffect, useId, useLayoutEffect, useRef, useState } from 'react'
import { ArrowUp, Keyboard, KeyboardOff, WifiOff } from 'lucide-react'

import type { SessionDetail } from '@/api/sessions'
import { AnswerButtons } from '@/components/AnswerButtons'
import { Lamp } from '@/components/Lamp'
import { Notice } from '@/components/Notice'
import { TerminalKeys } from '@/components/TerminalKeys'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import type { ClaimState, Connection, SessionSocket } from '@/lib/sessionSocket'
import { toneRail, toneText } from '@/lib/tone'
import { cn } from '@/lib/utils'

/** The waiting kinds the message box is off for, as a Telegram reply is refused
 *  for them: a dialog whose highlighted default text plus Enter would confirm,
 *  and the startup and usage-limit menus, which take Enter as a pick with no
 *  spool marker behind them for the agent's guard to see. */
const DIALOG_KINDS = ['permission', 'question', 'elicitation', 'notify', 'startup', 'quota']

/** core writes its reason for Telegram; inside the panel "the panel" points
 *  nowhere, and the terminal is right here. */
const IN_PANEL = 'Answer in the panel'
const IN_TERMINAL = 'Answer in the terminal'

const DIALOG_HINT = 'Off while a dialog is open - typing here would answer it'
const DIALOG_OPEN = 'Not sent - a dialog is open. Answer it with the buttons or in the terminal'
const NOT_CONFIRMED = 'Not confirmed - check the terminal before sending again'

/** The relay drops a keys frame longer than this (`relay.MAX_KEYS_CHARS`). */
const MAX_TEXT = 8192

/** The message box grows with what is typed, up to this many lines, then
 *  scrolls inside itself. */
const MAX_ROWS = 6

/** A question longer than this is clamped to six lines behind "Show all", so
 *  a long one cannot push its own answer buttons off a phone screen. Counted
 *  from the text, not measured: no layout read in render. */
const CLAMP_LINES = 6
const CLAMP_CHARS = 360

/** Who holds the keyboard, and the one control that changes it (spec 6.3, the
 *  claim strip). The dock and the terminal both show it, from the same frame
 *  of the same socket, so they say it in the same words: this component is
 *  where those words live.
 *
 *  The words are lower case in the source because tests read them; the strip
 *  draws them in sentence case with `first-letter:uppercase`, which changes
 *  the look and not the text. */
export function KeyboardClaim({ writer, taken, offline = false, canClaim, onClaim, onRelease }: {
  writer: boolean
  taken: boolean
  offline?: boolean
  canClaim: boolean
  onClaim: () => void
  onRelease: () => void
}) {
  const word = writer ? 'you have the keyboard' : taken ? 'another viewer took the keyboard' : 'read only'
  const tone = writer ? toneText.good : taken ? toneText.warn : 'text-muted-foreground'
  const Icon = writer ? Keyboard : KeyboardOff
  return (
    <div className="flex flex-wrap items-center justify-between gap-x-3 gap-y-1 text-meta">
      <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
        {offline && (
          <span className={cn('inline-flex items-center gap-1.5 font-medium', toneText.warn)}>
            <WifiOff aria-hidden="true" strokeWidth={1.75} className="size-4 shrink-0" />
            <span>Mac offline</span>
          </span>
        )}
        <span className={cn('inline-flex items-center gap-1.5', tone)}>
          <Icon aria-hidden="true" strokeWidth={1.75} className="size-4 shrink-0" />
          <span className="inline-block first-letter:uppercase">{word}</span>
        </span>
      </div>
      {writer ? (
        // "Release keyboard" and not "Release", so the two states of the one
        // control read as a pair rather than as two controls.
        <Button size="sm" variant="ghost" onClick={onRelease}>Release keyboard</Button>
      ) : (
        <Button size="sm" variant="outline" disabled={!canClaim} onClick={onClaim}>
          Claim keyboard
        </Button>
      )}
    </div>
  )
}

/** The question core is waiting on, clamped when it is long. Keyed by its
 *  marker by the caller, so a new question starts clamped again. */
function Question({ text }: { text: string }) {
  const [all, setAll] = useState(false)
  const long = text.split('\n').length > CLAMP_LINES || text.length > CLAMP_CHARS
  return (
    <>
      <p className={cn('whitespace-pre-wrap break-words text-body', long && !all && 'line-clamp-6')}>
        {text}
      </p>
      {long && !all && (
        // Ghost with its padding pulled back: the word sits on the text's
        // edge and the target stays 44px under a finger.
        <Button size="sm" variant="ghost" className="-ml-3 self-start" onClick={() => setAll(true)}>
          Show all
        </Button>
      )}
    </>
  )
}

/** The controls under every tab of a platform or local session (spec 11.2):
 *  a message box, the quick keys and the answer buttons. All of it goes as
 *  keys frames on the screen's one socket, under the same writer claim as
 *  the terminal - so claiming here and claiming in the terminal are one act.
 *
 *  The message is ONE acked frame, the text and then Enter, guarded: the agent
 *  refuses it while a dialog is open, whose highlighted default Enter would
 *  confirm, and the box is off while core says one is. A newline typed in the
 *  box stays a newline in Claude Code's input (spike row 20).
 *
 *  Drawn as the dock (spec 6.3): the claim strip, then the attention card when
 *  core is waiting, the composer and the keys row for the writer. One
 *  `section` and no positioning of its own - the Session frame places it. */
export function ControlStrip({ socket, detail, onAnswered }: {
  socket: SessionSocket
  detail: SessionDetail
  onAnswered: () => void
}) {
  const [claim, setClaim] = useState<ClaimState>({ writer: false, taken: false })
  const [online, setOnline] = useState(true)
  const [connection, setConnection] = useState<Connection>('connecting')
  const [text, setText] = useState('')
  const [sending, setSending] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  const messageId = useId()
  const headingId = useId()
  const hintId = useId()
  const box = useRef<HTMLTextAreaElement>(null)

  useEffect(() => {
    const offs = [socket.onClaim(setClaim), socket.onAgent(setOnline), socket.onConnection(setConnection)]
    return () => { for (const off of offs) off() }
  }, [socket])

  const { session, answer } = detail
  const asking = session.state === 'needs_input'
  const dialog = asking && DIALOG_KINDS.includes(session.needs_input_kind ?? '')
  const marker = asking ? session.markers[0] : undefined
  const question = marker?.text
  const offline = !online
  const reason = answer.reason === IN_PANEL ? IN_TERMINAL : answer.reason
  // One row per typed line, from the text alone; the dialog hint is long
  // enough to wrap on a phone, so it gets two.
  const rows = Math.min(MAX_ROWS, Math.max(dialog && !text ? 2 : 1, text.split('\n').length))

  // A long line WRAPS into more rows than it has newlines, which the count
  // above cannot see: after layout, grow the box to what it holds. The
  // `max-h` on the box (MAX_ROWS lines of 1.5rem plus its padding) caps it,
  // and past that it scrolls.
  // jsdom lays nothing out (scrollHeight 0), so there the rows stand.
  useLayoutEffect(() => {
    const el = box.current
    if (!el) return
    el.style.height = ''
    if (el.scrollHeight > el.clientHeight) el.style.height = `${el.scrollHeight}px`
  }, [text, rows, claim.writer])

  async function send(e?: { preventDefault(): void }) {
    e?.preventDefault()
    if (!text || sending || dialog) return
    setSending(true)
    setNote(null)
    const result = await socket.sendMessage(text)
    setSending(false)
    if (result === 'sent') setText('')
    else setNote(result === 'dialog_open' ? DIALOG_OPEN : NOT_CONFIRMED)
  }

  return (
    <section aria-labelledby={headingId} className="flex min-w-0 flex-col gap-2 p-3">
      {!asking && <h2 id={headingId} className="sr-only">Controls</h2>}
      <KeyboardClaim
        writer={claim.writer}
        taken={claim.taken}
        offline={offline}
        canClaim={!offline && connection === 'open'}
        onClaim={() => { void socket.claim() }}
        onRelease={() => socket.release()}
      />
      {/* The attention card. It stays mounted after the answer, because
          AnswerButtons keeps its "sent" or "no longer open" note readable
          across the refetch that ends the wait. When nothing in it shows, it
          takes its gap back (`-mb-2` while no child has content). The tint is
          the `/10` that measures 4.94:1 for the signal text over `--raised`
          (DESIGN.md 2.2), not a chip's `/15`.

          The live region is the heading and the question only, and it is
          there before the question is, so a new question is announced once
          when it lands. The answer buttons sit outside it: their notes are
          `Notice`s with their own status / alert role, and inside a polite
          region a note would be announced twice. */}
      <div
        className={cn(
          '[&:not(:has(>:not(:empty)))]:-mb-2',
          asking && cn('flex flex-col gap-3 rounded-lg bg-st-blocked/10 p-3', toneRail.blocked),
        )}
      >
        <div aria-live="polite" className={cn(asking && 'flex flex-col gap-3')}>
          {asking && (
            <>
              <h2 id={headingId} className={cn('flex items-center gap-2 text-meta font-semibold', toneText.blocked)}>
                <Lamp tone="blocked" motion="ping" />
                Needs your answer
              </h2>
              {question && <Question key={marker?.id} text={question} />}
            </>
          )}
        </div>
        <AnswerButtons socket={socket} detail={detail} onAnswered={onAnswered} />
        {dialog && answer.buttons.length === 0 && reason && (
          <p className="text-body text-muted-foreground">{reason}</p>
        )}
      </div>
      {claim.writer && (
        <>
          <form onSubmit={(e) => { void send(e) }} className="flex flex-col gap-2">
            <label htmlFor={messageId} className="sr-only">Message</label>
            <div
              className={cn(
                'flex items-end gap-1 rounded-xl border border-input bg-surface p-1.5',
                'has-[textarea:focus-visible]:ring-2 has-[textarea:focus-visible]:ring-ring has-[textarea:focus-visible]:ring-offset-2 has-[textarea:focus-visible]:ring-offset-background',
                (dialog || offline) && 'opacity-60',
              )}
            >
              <Textarea
                ref={box}
                id={messageId}
                value={text}
                rows={rows}
                maxLength={MAX_TEXT}
                placeholder={dialog ? DIALOG_HINT : 'Message'}
                aria-describedby={dialog ? hintId : undefined}
                disabled={offline || dialog || sending}
                className="max-h-[9.75rem] min-h-0 flex-1 resize-none border-0 bg-transparent px-2 py-1.5 focus-visible:ring-0 focus-visible:ring-offset-0 disabled:opacity-100"
                onChange={(e) => setText(e.target.value)}
                onKeyDown={(e) => {
                  // A plain Enter is a newline in the box, as it is in Claude
                  // Code's own input; Cmd or Ctrl with it sends.
                  if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) void send(e)
                }}
              />
              <Button
                type="submit"
                size="icon"
                aria-label="Send"
                className="size-9 shrink-0 rounded-full coarse:size-11"
                disabled={offline || dialog || sending || !text}
              >
                <ArrowUp aria-hidden="true" strokeWidth={1.75} />
              </Button>
            </div>
            {/* The placeholder says it on screen; this says it to a screen
                reader, which does not reliably read a placeholder. */}
            {dialog && <p id={hintId} className="sr-only">{DIALOG_HINT}</p>}
            {note && <Notice tone="warn">{note}</Notice>}
          </form>
          <TerminalKeys onKey={(bytes) => { socket.sendKeys(bytes) }} disabled={offline} />
        </>
      )}
    </section>
  )
}
