// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/AgentInput.tsx (MIT)
// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/AgentQuestionBanner.tsx (MIT)

import { useEffect, useId, useLayoutEffect, useMemo, useRef, useState } from 'react'
import {
  ArrowUp, CircleHelp, Keyboard, ListChecks, ShieldQuestion, Square, WifiOff, type LucideIcon,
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
import { useLiveFacts } from '@/chat/derive'
import { QuestionForm } from '@/components/QuestionForm'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import { agentLabel } from '@/lib/agents'
import { primaryAction } from '@/lib/composerAction'
import { clearDraft, loadDraft, saveDraft } from '@/lib/drafts'
import { finalizeMessage, loneCommand, savesDefaultModel } from '@/lib/mentions'
import type { Ack, Connection, SessionSocket } from '@/lib/sessionSocket'
import { statusLabel, statusTone, toneText } from '@/lib/tone'
import { cn } from '@/lib/utils'

const NOT_CONFIRMED = 'Not confirmed - check the chat before sending again'
const TOO_LONG = 'Too long to send - a message is at most 256 KiB'
const notACommand = (name: string) => `Pick a command from the list - /${name} is not one`
const LIST_LOADING = 'The command list is still loading - try again in a moment'
const USE_MODEL_CHIP = "Use the model chip - it changes this session's model, not the Mac's default"
const STEERED = 'Sent into the running turn'
const NOT_STOPPED = 'Not stopped - try again'
const NOT_SENT_OFFLINE = 'Not sent - the Mac is offline'

/** What a refused message says, by the relay's reason, in the words of the session's agent;
 *  any other reason (the socket was not open, no answer came) leaves it unknown whether the
 *  message arrived. */
function promptRefusal(reason: string, agent: string): string | undefined {
  return {
    busy: `${agent} is still starting - try again in a moment`,
    too_long: TOO_LONG,
    offline: NOT_SENT_OFFLINE,
    not_mapped: 'Not sent - the agent does not know this session',
    stale: `Not sent - ${agent} stopped before it got it`,
    model_command: USE_MODEL_CHIP,
  }[reason]
}

/** The send chord's modifier as this keyboard prints it: Cmd on a Mac (and an
 *  iPad with a keyboard), Ctrl everywhere else - both send (the box takes
 *  either), so this is the hint's word only. */
function sendModifier(): 'Cmd' | 'Ctrl' {
  const nav = navigator as Navigator & { userAgentData?: { platform?: string } }
  const platform = nav.userAgentData?.platform || nav.platform || ''
  return /mac|iphone|ipad|ipod/i.test(platform) ? 'Cmd' : 'Ctrl'
}

/** The agent refuses a prompt over this many bytes (`TEXT_MAX_BYTES`). */
const MAX_BYTES = 256 * 1024

/** A draft is saved this long after the last keystroke. */
const DRAFT_SAVE_MS = 400

/** The message box grows with what is typed, up to this many lines, then
 *  scrolls inside itself. */
const MAX_ROWS = 6

/** A question longer than this is clamped to six lines behind "Show all", so
 *  a long one cannot push its own answer buttons off a phone screen. Counted
 *  from the text, not measured: no layout read in render. */
const CLAMP_LINES = 6
const CLAMP_CHARS = 360

/** The answer card's icon, by what core is waiting on. A kind with
 *  no icon of its own (notify, startup, quota, one core adds later) gets the
 *  orange lamp, which pings once as the card lands. */
const KIND_ICON: Record<string, LucideIcon> = {
  permission: ShieldQuestion,
  question: CircleHelp,
  ask: CircleHelp,
  elicitation: ListChecks,
}

/** The status row's word for a live session's state (Happy's status
 *  row). A state this map has never heard of prints as the chips
 *  print it. */
const STATE_WORD: Record<string, string> = {
  running: 'working',
  needs_input: 'waiting for you',
  idle: 'idle',
  starting: 'starting',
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

/** The controls under every tab of a platform session: the answer buttons and the message
 *  box. A message is ONE acked `prompt` frame holding the text as it is typed (a newline stays
 *  a newline), and Stop is an acked `interrupt`; neither needs more than the open socket.
 *  Drawn as the dock (Happy's AgentInput). The box keeps a draft per session, saved 400 ms
 *  after the last keystroke and deleted once a message is acked; the composer's slots read it
 *  all through `ComposerContext`. */
export function ControlStrip({ socket, detail, onAnswered, features = false, machine = null }: {
  socket: SessionSocket
  detail: SessionDetail
  onAnswered: () => void
  features?: boolean
  /** The session's Mac: its models for the chips, its offline help on the "Mac offline" line. */
  machine?: Machine | null
}) {
  const sessionId = detail.session.id
  const live = useLiveFacts()
  const [online, setOnline] = useState(true)
  const [connection, setConnection] = useState<Connection>('connecting')
  const [text, setTextState] = useState(() => loadDraft(sessionId)?.text ?? '')
  const [sending, setSending] = useState(false)
  const [stopping, setStopping] = useState(false)
  const [note, setNote] = useState<string | null>(null)
  // A message sent during a turn: Claude queues it until the turn ends, Codex steers the
  // running turn with it. Said until the session leaves `running`.
  const [sent, setSent] = useState<'queued' | 'steered' | null>(null)
  const messageId = useId()
  const headingId = useId()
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
    const offs = [socket.onAgent(setOnline), socket.onConnection(setConnection)]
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

  const { session } = detail
  const working = session.state === 'running'
  if (sent !== null && !working) setSent(null)
  const agentName = agentLabel(session.agent)
  const asking = session.state === 'needs_input'
  const marker = asking ? session.markers[0] : undefined
  const question = marker?.text
  const offline = !online
  const kind = marker?.kind ?? session.needs_input_kind ?? ''
  const KindIcon: LucideIcon | undefined = KIND_ICON[kind]
  const token = marker?.tool_name || kind
  const action = primaryAction({
    hasText: text !== '', offline, working,
  })
  // One row per typed line, from the text alone.
  const rows = Math.min(MAX_ROWS, Math.max(1, text.split('\n').length))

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
  }, [text, rows])

  async function stop() {
    if (stopping) return
    setStopping(true)
    setNote(null)
    const ack = await socket.interrupt()
    setStopping(false)
    if (!ack.ok) setNote(ack.reason === 'offline' ? NOT_SENT_OFFLINE : NOT_STOPPED)
  }

  async function send(e?: { preventDefault(): void }) {
    e?.preventDefault()
    if (!text || sending) return
    // The agent refuses a longer prompt; the closing space of `finalizeMessage` or an
    // inserted path can push a box that looked short over the cap.
    const message = finalizeMessage(text)
    if (new TextEncoder().encode(message).length > MAX_BYTES) {
      setNote(TOO_LONG)
      return
    }
    // Typed, `/model` and `/effort` save the Mac's default.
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
    setSent(null)
    const ack: Ack = await socket.sendPrompt(message)
    setSending(false)
    if (ack.ok) {
      setSent(ack.steered === true ? 'steered' : ack.queued === true ? 'queued' : null)
      typed.current = false
      textRef.current = ''
      setTextState('')
      clearDraft(sessionId)
      for (const listener of [...sentListeners.current]) listener()
    } else {
      // Not sent, or not known to be: the text stays, in the box and stored.
      typed.current = false
      saveDraft(sessionId, textRef.current)
      setNote(promptRefusal(ack.reason ?? '', agentName) ?? NOT_CONFIRMED)
    }
  }

  const api = useMemo<ComposerApi>(() => ({
    session, machine, socket, offline, features, text, textareaRef: box, ...composer,
  }), [session, machine, socket, offline, features, text, composer])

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
          <QuestionForm socket={socket} detail={detail} onAnswered={onAnswered} />
        </div>
        <ComposerAbove gauge={false} />
        {/* An offline Mac over an empty chat is said in its middle, with What to check,
            and in the header; over a chat this line says it in place of the box. */}
        {!(offline && !live.hasChat) && (
          <div className="flex min-h-8 flex-wrap items-center gap-x-3 gap-y-1 text-caption">
            <SessionStatus state={session.state} offline={offline} connection={connection} />
            {offline && machine && <OfflineHelp machine={machine} variant="sheet" />}
          </div>
        )}
        {/* An offline Mac takes nothing, so there is no box to type in; the draft waits
            here and the box comes back with the Mac. */}
        {!offline && (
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
              offline && 'opacity-60',
            )}
          >
            <ComposerAttachments />
            <Textarea
              ref={box}
              id={messageId}
              value={text}
              rows={rows}
              placeholder="Message"
              disabled={offline || sending}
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
              {/* A hint for a keyboard, so only where there is a mouse
                  (a phone has no Cmd key to press), and only from 1024px:
                  narrower, the chips take the room and the hint goes first. */}
              <span className="hidden h-9 shrink-0 items-center gap-1.5 whitespace-nowrap rounded-full bg-card px-2.5 text-caption font-normal text-muted-foreground lg:[@media(pointer:fine)]:inline-flex">
                <Keyboard aria-hidden="true" strokeWidth={1.75} className="size-3.5 shrink-0" />
                {sendModifier()}+Enter to send
              </span>
              <div className="ml-auto flex shrink-0 items-center gap-1">
                <ComposerTools />
                {action === 'interrupt' ? (
                  <Button
                    type="button"
                    variant="pill"
                    size="icon"
                    aria-label="Stop"
                    className="ml-auto size-9 shrink-0 coarse:size-11"
                    disabled={stopping}
                    onClick={() => { void stop() }}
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
          {note && <Notice tone="warn">{note}</Notice>}
          {sent !== null && !note && (
            <Notice tone="idle">{sent === 'steered' ? STEERED : `Queued - ${agentName} reads it when this turn ends`}</Notice>
          )}
        </form>
        )}
      </section>
    </ComposerContext.Provider>
  )
}
