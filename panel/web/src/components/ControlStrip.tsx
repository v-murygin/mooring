import { useEffect, useId, useState } from 'react'

import type { SessionDetail } from '@/api/sessions'
import { AnswerButtons } from '@/components/AnswerButtons'
import { Field } from '@/components/Field'
import { Notice } from '@/components/Notice'
import { Section } from '@/components/Section'
import { Well } from '@/components/Surface'
import { TerminalKeys } from '@/components/TerminalKeys'
import { Button } from '@/components/ui/button'
import { Textarea } from '@/components/ui/textarea'
import type { ClaimState, Connection, SessionSocket } from '@/lib/sessionSocket'
import { toneText } from '@/lib/tone'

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

/** The controls under every tab of a platform or local session (spec 11.2):
 *  a message box, the quick keys and the answer buttons. All of it goes as
 *  keys frames on the screen's one socket, under the same writer claim as
 *  the terminal - so claiming here and claiming in the terminal are one act.
 *
 *  The message is ONE acked frame, the text and then Enter, guarded: the agent
 *  refuses it while a dialog is open, whose highlighted default Enter would
 *  confirm, and the box is off while core says one is. A newline typed in the
 *  box stays a newline in Claude Code's input (spike row 20). */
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

  useEffect(() => {
    const offs = [socket.onClaim(setClaim), socket.onAgent(setOnline), socket.onConnection(setConnection)]
    return () => { for (const off of offs) off() }
  }, [socket])

  const { session, answer } = detail
  const asking = session.state === 'needs_input'
  const dialog = asking && DIALOG_KINDS.includes(session.needs_input_kind ?? '')
  const question = asking ? session.markers[0]?.text : null
  const offline = !online
  const reason = answer.reason === IN_PANEL ? IN_TERMINAL : answer.reason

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
    <Section
      title={asking ? 'Needs your answer' : 'Controls'}
      tone={asking ? 'blocked' : undefined}
      action={
        <div className="flex items-center gap-2 text-meta">
          {offline && <span className={toneText.warn}>Mac offline</span>}
          {claim.writer ? (
            <>
              <span className={toneText.good}>you have the keyboard</span>
              <Button size="sm" variant="outline" onClick={() => socket.release()}>
                Release keyboard
              </Button>
            </>
          ) : (
            <>
              {claim.taken && (
                <span className={toneText.warn}>another viewer took the keyboard</span>
              )}
              <Button
                size="sm"
                variant="outline"
                disabled={offline || connection !== 'open'}
                onClick={() => { void socket.claim() }}
              >
                Claim keyboard
              </Button>
            </>
          )}
        </div>
      }
    >
      <div className="space-y-3">
        {question && (
          <Well><p className="whitespace-pre-wrap break-words text-body">{question}</p></Well>
        )}
        <AnswerButtons socket={socket} detail={detail} onAnswered={onAnswered} />
        {dialog && answer.buttons.length === 0 && reason && (
          <p className="text-body text-muted-foreground">{reason}</p>
        )}
        {claim.writer ? (
          <>
            <form onSubmit={(e) => { void send(e) }} className="space-y-2">
              <Field label="Message" htmlFor={messageId}>
                <Textarea
                  id={messageId}
                  value={text}
                  rows={2}
                  maxLength={MAX_TEXT}
                  disabled={offline || dialog || sending}
                  onChange={(e) => setText(e.target.value)}
                  onKeyDown={(e) => {
                    // A plain Enter is a newline in the box, as it is in Claude
                    // Code's own input; Cmd or Ctrl with it sends.
                    if (e.key === 'Enter' && (e.metaKey || e.ctrlKey)) void send(e)
                  }}
                />
              </Field>
              {dialog && <p className="text-meta text-muted-foreground">{DIALOG_HINT}</p>}
              <Button type="submit" disabled={offline || dialog || sending || !text}>Send</Button>
              {note && <Notice tone="warn">{note}</Notice>}
            </form>
            <TerminalKeys onKey={(bytes) => { socket.sendKeys(bytes) }} disabled={offline} />
          </>
        ) : (
          !asking && (
            <p className="text-meta text-muted-foreground">
              Claim the keyboard to type into this session.
            </p>
          )
        )}
      </div>
    </Section>
  )
}
