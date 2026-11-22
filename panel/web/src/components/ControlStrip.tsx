// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/AgentInput.tsx (MIT)
// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/AgentQuestionBanner.tsx (MIT)

import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState, type ReactNode } from 'react'
import {
  ArrowUp, CircleHelp, Keyboard, KeyboardOff, ListChecks, ShieldQuestion, Square, WifiOff, type LucideIcon,
} from 'lucide-react'

import type { Machine } from '@/api/machines'
import type { SessionDetail } from '@/api/sessions'
import { AnswerButtons } from '@/components/AnswerButtons'
import { ComposerAbove } from '@/components/composer/ComposerAbove'
import { ComposerAttachments } from '@/components/composer/ComposerAttachments'
import { ComposerAutocomplete } from '@/components/composer/ComposerAutocomplete'
import { ComposerChips } from '@/components/composer/ComposerChips'
import { ComposerContext, type ComposerApi, type CommandVerdict } from '@/components/composer/ComposerContext'
import { ComposerTools } from '@/components/composer/ComposerTools'
import { Lamp } from '@/components/Lamp'
import { Notice } from '@/components/Notice'
import { OfflineHelp } from '@/components/OfflineHelp'
import { TerminalKeys } from '@/components/TerminalKeys'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { primaryAction } from '@/lib/composerAction'
import { clearDraft, loadDraft, saveDraft } from '@/lib/drafts'
import { finalizeMessage, loneCommand, savesDefaultModel } from '@/lib/mentions'
import type { ClaimState, Connection, SessionSocket } from '@/lib/sessionSocket'
import { statusLabel, statusTone, toneText } from '@/lib/tone'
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
const TOO_LONG = 'Too long to send - a message is at most 8192 characters'
const notACommand = (name: string) => `Pick a command from the list - /${name} is not one`
const LIST_LOADING = 'The command list is still loading - try again in a moment'
const USE_MODEL_CHIP = 'Change the model with the model chip - it restarts the session safely'

/** The Esc key's bytes: what the Esc key chip sends, and what Interrupt sends. */
const ESC = '\x1b'

/** The send chord's modifier as this keyboard prints it: Cmd on a Mac (and an
 *  iPad with a keyboard), Ctrl everywhere else - both send (the box takes
 *  either), so this is the hint's word only. */
function sendModifier(): 'Cmd' | 'Ctrl' {
  const nav = navigator as Navigator & { userAgentData?: { platform?: string } }
  const platform = nav.userAgentData?.platform || nav.platform || ''
  return /mac|iphone|ipad|ipod/i.test(platform) ? 'Cmd' : 'Ctrl'
}

/** The relay drops a keys frame longer than this (`relay.MAX_KEYS_CHARS`). */
const MAX_TEXT = 8192

/** A draft is saved this long after the last keystroke (spec P8). */
const DRAFT_SAVE_MS = 400

/** The message box grows with what is typed, up to this many lines, then
 *  scrolls inside itself. */
const MAX_ROWS = 6

/** A question longer than this is clamped to six lines behind "Show all", so
 *  a long one cannot push its own answer buttons off a phone screen. Counted
 *  from the text, not measured: no layout read in render. */
const CLAMP_LINES = 6
const CLAMP_CHARS = 360

/** The answer card's icon, by what core is waiting on (spec 3.5). A kind with
 *  no icon of its own (notify, startup, quota, one core adds later) gets the
 *  orange lamp, which pings once as the card lands. */
const KIND_ICON: Record<string, LucideIcon> = {
  permission: ShieldQuestion,
  question: CircleHelp,
  ask: CircleHelp,
  elicitation: ListChecks,
}

/** The status row's word for a live session's state (spec 6.4, Happy's
 *  status row). A state this map has never heard of prints as the chips
 *  print it. */
const STATE_WORD: Record<string, string> = {
  running: 'working',
  needs_input: 'waiting for you',
  idle: 'idle',
  starting: 'starting',
}

/** Who holds the keyboard, and the one control that changes it. The dock and
 *  (where a screen asks for it) the terminal both show it, from the same frame
 *  of the same socket, so they say it in the same words: this component is
 *  where those words live.
 *
 *  `status` is what sits on the row's left: the dock puts the session's state
 *  there (Happy's status row), so the state and the claim read as one line.
 *
 *  The words are lower case in the source because tests read them; the row
 *  draws them in sentence case with `first-letter:uppercase`, which changes
 *  the look and not the text. */
export function KeyboardClaim({ writer, taken, canClaim, onClaim, onRelease, status }: {
  writer: boolean
  taken: boolean
  canClaim: boolean
  onClaim: () => void
  onRelease: () => void
  status?: ReactNode
}) {
  const word = writer ? 'you have the keyboard' : taken ? 'another viewer took the keyboard' : 'read only'
  const tone = writer ? toneText.good : taken ? toneText.warn : 'text-muted-foreground'
  const Icon = writer ? Keyboard : KeyboardOff
  return (
    <div className="flex min-h-8 flex-wrap items-center justify-between gap-x-3 gap-y-1 text-caption">
      <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">{status}</div>
      {/* `ml-auto`: when a phone wraps the row, the claim still sits on the right. */}
      <div className="ml-auto flex min-w-0 flex-wrap items-center justify-end gap-x-2 gap-y-1">
        <span className={cn('inline-flex min-w-0 items-center gap-1.5', tone)}>
          <Icon aria-hidden="true" strokeWidth={1.75} className="size-4 shrink-0" />
          <span className="inline-block first-letter:uppercase">{word}</span>
        </span>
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
    </div>
  )
}

/** The left of the status row: the Mac being unreachable outranks the socket
 *  being down, which outranks the session's own state - both make that state
 *  a stale reading. */
function SessionStatus({ state, offline, connection }: {
  state: string
  offline: boolean
  connection: Connection
}) {
  if (offline) {
    return (
      <span className={cn('inline-flex items-center gap-1.5', toneText.warn)}>
        <WifiOff aria-hidden="true" strokeWidth={1.75} className="size-4 shrink-0" />
        <span>Mac offline</span>
      </span>
    )
  }
  if (connection === 'closed') {
    return (
      <span className="inline-flex items-center gap-2 text-muted-foreground">
        <Lamp tone="idle" hollow />
        <span>reconnecting</span>
      </span>
    )
  }
  const tone = statusTone(state)
  return (
    <span
      data-state={state}
      className={cn('inline-flex items-center gap-2', tone === 'idle' ? 'text-muted-foreground' : toneText[tone])}
    >
      <Lamp
        tone={tone}
        hollow={state === 'starting'}
        motion={state === 'running' || state === 'starting' ? 'breathe' : 'none'}
      />
      <span>{STATE_WORD[state] ?? statusLabel(state)}</span>
    </span>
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

/** The controls under every tab of a platform or local session (spec 11.5):
 *  the answer buttons, the quick keys and a message box. All of it goes as
 *  keys frames on the screen's one socket, under the same writer claim as
 *  the terminal - so claiming here and claiming in the terminal are one act.
 *
 *  The message is ONE acked frame, the text and then Enter, guarded: the agent
 *  refuses it while a dialog is open, whose highlighted default Enter would
 *  confirm, and the box is off while core says one is. A newline typed in the
 *  box stays a newline in Claude Code's input (spike row 20).
 *
 *  Drawn as the dock (spec 6.4, Happy's AgentInput): the answer card when core
 *  is waiting, the status row with the claim, then for the writer the keys
 *  row and the composer, whose one round button sends, or interrupts a
 *  working session while the box is empty. One `section` and no positioning
 *  of its own - the Session frame places it.
 *
 *  The box keeps a draft per session in this browser (spec P8): restored on
 *  mount, saved 400 ms after the last keystroke (and on unmount), deleted only
 *  once a message is acked as sent. Every message goes out through
 *  `finalizeMessage`. The composer's slots (`composer/*`) read it all through
 *  `ComposerContext`; `features` says the machine's agent is 0.4.0+. */
export function ControlStrip({ socket, detail, onAnswered, features = false, machine = null }: {
  socket: SessionSocket
  detail: SessionDetail
  onAnswered: () => void
  features?: boolean
  /** The session's Mac, for the offline help on the "Mac offline" line. */
  machine?: Machine | null
}) {
  const sessionId = detail.session.id
  const [claim, setClaim] = useState<ClaimState>({ writer: false, taken: false })
  const [online, setOnline] = useState(true)
  const [connection, setConnection] = useState<Connection>('connecting')
  const [text, setTextState] = useState(() => loadDraft(sessionId)?.text ?? '')
  const [sending, setSending] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  const messageId = useId()
  const headingId = useId()
  const hintId = useId()
  const box = useRef<HTMLTextAreaElement>(null)
  // The text as last set, ahead of the render that shows it: two inserts in a
  // row (two uploads landing) must each see the other.
  const textRef = useRef(text)
  // Typed since the last save or send: a restored draft is not re-saved.
  const typed = useRef(false)
  const caret = useRef<number | null>(null)
  const sentListeners = useRef(new Set<() => void>())
  const commandGate = useRef<((message: string) => CommandVerdict) | null>(null)

  useEffect(() => {
    const offs = [socket.onClaim(setClaim), socket.onAgent(setOnline), socket.onConnection(setConnection)]
    return () => { for (const off of offs) off() }
  }, [socket])

  useEffect(() => {
    if (!typed.current) return
    const timer = window.setTimeout(() => {
      if (!typed.current) return
      typed.current = false
      saveDraft(sessionId, text)
    }, DRAFT_SAVE_MS)
    return () => window.clearTimeout(timer)
  }, [sessionId, text])
  // Leaving within the 400 ms (a tab switch to another session, the session
  // ending) still keeps what was typed.
  useEffect(() => () => {
    if (typed.current) saveDraft(sessionId, textRef.current)
  }, [sessionId])

  const composer = useMemo(() => {
    const setText = (t: string) => {
      textRef.current = t
      typed.current = true
      setTextState(t)
    }
    return {
      setText,
      insertAtCaret(t: string) {
        const now = textRef.current
        const el = box.current
        const start = el ? Math.min(el.selectionStart ?? now.length, now.length) : now.length
        const end = el ? Math.min(Math.max(el.selectionEnd ?? start, start), now.length) : start
        caret.current = start + t.length
        setText(now.slice(0, start) + t + now.slice(end))
      },
      note: (message: string) => setNote(message),
      onSent(listener: () => void) {
        sentListeners.current.add(listener)
        return () => { sentListeners.current.delete(listener) }
      },
      commandGate(gate: (message: string) => CommandVerdict) {
        commandGate.current = gate
        return () => { if (commandGate.current === gate) commandGate.current = null }
      },
    }
  }, [])

  // After an insert, the caret goes after what was inserted.
  useLayoutEffect(() => {
    const el = box.current
    if (caret.current === null || !el) return
    el.setSelectionRange(caret.current, caret.current)
    caret.current = null
  }, [text])

  const { session, answer } = detail
  const asking = session.state === 'needs_input'
  const dialog = asking && DIALOG_KINDS.includes(session.needs_input_kind ?? '')
  const marker = asking ? session.markers[0] : undefined
  const question = marker?.text
  const offline = !online
  const reason = answer.reason === IN_PANEL ? IN_TERMINAL : answer.reason
  const kind = marker?.kind ?? session.needs_input_kind ?? ''
  const KindIcon: LucideIcon | undefined = KIND_ICON[kind]
  const token = marker?.tool_name || kind
  const action = primaryAction({
    hasText: text !== '', writer: claim.writer, dialog, offline, working: session.state === 'running',
  })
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

  // Every key leaves through here - the chips and Interrupt alike - into the
  // socket's own claim gate, which drops it unless this tab is the writer on
  // an open connection.
  function sendKey(bytes: string) {
    socket.sendKeys(bytes)
  }

  async function send(e?: { preventDefault(): void }) {
    e?.preventDefault()
    if (!text || sending || dialog) return
    // `maxLength` stops typing only: an inserted path or the closing space of
    // `finalizeMessage` can pass the cap, and the relay drops such a frame
    // without an answer.
    const message = finalizeMessage(text)
    if (message.length > MAX_TEXT) {
      setNote(TOO_LONG)
      return
    }
    // Typed, `/model` and `/effort` save the Mac's default (spike S2).
    if (savesDefaultModel(message)) {
      setNote(USE_MODEL_CHIP)
      return
    }
    // Claude Code runs its menu's top entry for a partial `/word` (`/hel` ran
    // `/help`): the `/` list completes it or refuses it, it is never sent.
    const name = loneCommand(message)
    const verdict = commandGate.current?.(message) ?? (name === null ? 'send' : 'refused')
    if (verdict !== 'send') {
      setNote(verdict === 'loading' ? LIST_LOADING
        : verdict === 'refused' && name !== null ? notACommand(name) : null)
      return
    }
    setSending(true)
    setNote(null)
    const result = await socket.sendMessage(message)
    setSending(false)
    if (result === 'sent') {
      typed.current = false
      textRef.current = ''
      setTextState('')
      clearDraft(sessionId)
      for (const listener of [...sentListeners.current]) listener()
    } else {
      // Not sent, or not known to be: the text stays, in the box and stored.
      typed.current = false
      saveDraft(sessionId, textRef.current)
      setNote(result === 'dialog_open' ? DIALOG_OPEN : NOT_CONFIRMED)
    }
  }

  const writer = claim.writer
  const api = useMemo<ComposerApi>(() => ({
    session, socket, writer, dialog, offline, features, text, textareaRef: box, ...composer,
  }), [session, socket, writer, dialog, offline, features, text, composer])

  return (
    <ComposerContext.Provider value={api}>
      <section
        aria-labelledby={headingId}
        className="mx-auto flex w-full min-w-0 max-w-[800px] flex-col gap-2 px-3 pb-safe pt-2"
      >
        {!asking && <h2 id={headingId} className="sr-only">Controls</h2>}
        {/* The answer card (Happy's question banner and permission footer). It
            stays mounted after the answer, because AnswerButtons keeps its
            "sent" or "no longer open" note readable across the refetch that
            ends the wait. When nothing in it shows, it takes its gap back
            (`-mb-2` while no child has content). The orange edge is spent here
            because this is the one thing on the screen waiting on the owner.

            The live region is the heading row and the question only, and it is
            there before the question is, so a new question is announced once
            when it lands. The answer buttons sit outside it: their notes are
            `Notice`s with their own status / alert role, and inside a polite
            region a note would be announced twice. */}
        <div
          className={cn(
            '[&:not(:has(>:not(:empty)))]:-mb-2',
            asking && 'flex flex-col gap-3 rounded-lg border border-st-blocked/40 bg-raised p-3',
          )}
        >
          <div aria-live="polite" className={cn(asking && 'flex flex-col gap-2')}>
            {asking && (
              <>
                <div className="flex min-w-0 items-center gap-2">
                  {KindIcon
                    ? <KindIcon aria-hidden="true" strokeWidth={1.75} className={cn('size-4 shrink-0', toneText.blocked)} />
                    : <Lamp tone="blocked" motion="ping" />}
                  <h2 id={headingId} className={cn('shrink-0 text-meta font-semibold', toneText.blocked)}>
                    Needs your answer
                  </h2>
                  {token && (
                    <span
                      translate="no"
                      className="min-w-0 truncate rounded-sm bg-card px-1.5 py-0.5 font-mono text-caption font-normal text-muted-foreground"
                    >
                      {token}
                    </span>
                  )}
                </div>
                {question && <Question key={marker?.id} text={question} />}
              </>
            )}
          </div>
          <AnswerButtons socket={socket} detail={detail} onAnswered={onAnswered} />
          {dialog && answer.buttons.length === 0 && reason && (
            <p className="text-body text-muted-foreground">{reason}</p>
          )}
        </div>
        <ComposerAbove gauge={!claim.writer} />
        <KeyboardClaim
          writer={claim.writer}
          taken={claim.taken}
          canClaim={!offline && connection === 'open'}
          onClaim={() => { void socket.claim() }}
          onRelease={() => socket.release()}
          status={(
            <>
              <SessionStatus state={session.state} offline={offline} connection={connection} />
              {offline && machine && <OfflineHelp machine={machine} variant="sheet" />}
            </>
          )}
        />
        {claim.writer && (
          <>
            <TerminalKeys onKey={sendKey} disabled={offline} />
            <form onSubmit={(e) => { void send(e) }} className="flex flex-col gap-2">
              <label htmlFor={messageId} className="sr-only">Message</label>
              {/* Happy's composer: one card, the box on top and the action row
                  under it. On `--raised`, as the answer card is: white on the
                  light ground, and in dark one step above the card grey, so
                  the card is a lit plane over the black ground and not only a
                  hairline. What sits inside it on a fill uses `--card`, the
                  plane below it in either theme. */}
              <div
                className={cn(
                  'relative flex flex-col rounded-lg border border-border bg-raised px-1.5 pb-1.5 pt-1',
                  'has-[textarea:focus-visible]:ring-2 has-[textarea:focus-visible]:ring-ring has-[textarea:focus-visible]:ring-offset-2 has-[textarea:focus-visible]:ring-offset-background',
                  (dialog || offline) && 'opacity-60',
                )}
              >
                <ComposerAttachments />
                <Textarea
                  ref={box}
                  id={messageId}
                  value={text}
                  rows={rows}
                  maxLength={MAX_TEXT}
                  placeholder={dialog ? DIALOG_HINT : 'Message'}
                  aria-describedby={dialog ? hintId : undefined}
                  disabled={offline || dialog || sending}
                  className="max-h-[9.75rem] min-h-0 resize-none border-0 bg-transparent px-2 py-1.5 text-base focus-visible:ring-0 focus-visible:ring-offset-0 disabled:opacity-100"
                  onChange={(e) => composer.setText(e.target.value)}
                  onKeyDown={(e) => {
                    // A plain Enter is a newline in the box, as it is in Claude
                    // Code's own input; Cmd or Ctrl with it sends.
                    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) void send(e)
                  }}
                />
                <ComposerAutocomplete />
                <div className="flex items-center justify-between gap-2 pl-1">
                  <ComposerChips />
                  {/* A hint for a keyboard, so only where there is a mouse:
                      a phone has no Cmd key to press. */}
                  <span className="hidden items-center gap-1.5 rounded-full bg-card px-2.5 py-1 text-caption font-normal text-muted-foreground [@media(pointer:fine)]:inline-flex">
                    <Keyboard aria-hidden="true" strokeWidth={1.75} className="size-3.5 shrink-0" />
                    {sendModifier()}+Enter to send
                  </span>
                  <div className="ml-auto flex shrink-0 items-center gap-1">
                    <ComposerTools />
                    {action === 'interrupt' ? (
                      // The Esc key's bytes, through the same gate as the Esc
                      // chip: Claude Code stops the turn on Esc.
                      <Button
                        type="button"
                        variant="pill"
                        size="icon"
                        aria-label="Interrupt"
                        className="ml-auto size-9 shrink-0 coarse:size-11"
                        onClick={() => sendKey(ESC)}
                      >
                        <Square aria-hidden="true" strokeWidth={1.75} className="fill-current" />
                      </Button>
                    ) : (
                      <Button
                        type="submit"
                        variant="pill"
                        size="icon"
                        aria-label="Send"
                        className="ml-auto size-9 shrink-0 coarse:size-11"
                        disabled={action !== 'send' || sending}
                      >
                        <ArrowUp aria-hidden="true" strokeWidth={1.75} />
                      </Button>
                    )}
                  </div>
                </div>
              </div>
              {/* The placeholder says it on screen; this says it to a screen
                  reader, which does not reliably read a placeholder. */}
              {dialog && <p id={hintId} className="sr-only">{DIALOG_HINT}</p>}
              {note && <Notice tone="warn">{note}</Notice>}
            </form>
          </>
        )}
      </section>
    </ComposerContext.Provider>
  )
}
