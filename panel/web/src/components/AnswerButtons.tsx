// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/tools/PermissionFooter.tsx (MIT)
// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/tools/views/InlineQuestionForm.tsx (MIT)

import { useEffect, useRef, useState } from 'react'
import { Check } from 'lucide-react'

import { answer, type Decision, type SessionDetail } from '@/api/sessions'
import { useLiveFacts } from '@/chat/derive'
import type { ChatItem } from '@/chat/items'
import { Markdown } from '@/chat/render/Markdown'
import { Clamp } from '@/chat/render/RawJson'
import { EditVisualizer } from '@/chat/render/tools/EditVisualizer'
import { Notice } from '@/components/Notice'
import { Button } from '@/components/ui/button'
import { decideAnswer, type Note } from '@/lib/decideAnswer'
import type { SessionSocket } from '@/lib/sessionSocket'
import { cn } from '@/lib/utils'

/** The panel's words for the decisions core offers. */
const LABELS: Record<Decision, string> = {
  allow: 'Allow',
  allow_always: 'Always allow',
  deny: 'Deny',
}

/** A decision's words for the session's agent: Codex's `allow_always` lasts the session only. */
function label(decision: Decision, agent: string): string {
  if (agent === 'codex' && decision === 'allow_always') return 'Allow for this session'
  return LABELS[decision] ?? decision
}

/** What the agent asks to do, from the item that carries the request: a command as text, an
 *  edit as its diff (which clamps itself), a plan as Markdown, any other tool by its title.
 *  Null when the item is not one of those or has nothing to show. */
function details(item: ChatItem): React.ReactNode {
  if (item.kind === 'plan') return item.text === '' ? null : <Clamp max="max-h-60"><Markdown text={item.text} /></Clamp>
  if (item.kind !== 'tool') return null
  if (item.tool_kind === 'command' && typeof item.detail?.command === 'string') {
    return (
      <Clamp max="max-h-60">
        <div className="flex items-start gap-2 rounded-md bg-card px-3 py-2 font-mono text-meta">
          <span aria-hidden="true" className="shrink-0 select-none text-muted-foreground">$</span>
          <span translate="no" className="min-w-0 whitespace-pre-wrap break-all">{item.detail.command}</span>
        </div>
      </Clamp>
    )
  }
  if (item.tool_kind === 'edit' && (item.detail?.diff !== undefined || (item.detail?.changes?.length ?? 0) > 0)) {
    const diff = EditVisualizer({ item })
    if (diff) return diff
  }
  return item.title === '' ? null : (
    <Clamp max="max-h-60"><p translate="no" className="min-w-0 break-words text-meta">{item.title}</p></Clamp>
  )
}

/** The same buttons as Telegram for the session's one open approval.
 *
 *  A press consumes the question in core (the compare-and-set), which returns the agent's
 *  request and the decision, then decides that request over the socket as ONE acked frame;
 *  an answer the agent did not take reopens the question. The pressed button is marked
 *  until the next question; a press that did not go through unmarks. */
export function AnswerButtons({ socket, detail, onAnswered }: {
  socket: SessionSocket
  detail: SessionDetail
  onAnswered: () => void
}) {
  const { session, answer: offer } = detail
  const marker = session.markers[0]
  // The chat's item that carries the marker's request, when a chat is open on it.
  const requests = useLiveFacts().requests
  const item = marker?.request_id ? requests[marker.request_id] ?? null : null
  const shown = item && details(item)
  const [busy, setBusy] = useState(false)
  // The state flag disables the buttons; this ref is what stops a second click
  // landing before React has re-rendered them disabled.
  const inFlight = useRef(false)
  const [note, setNote] = useState<Note | null>(null)
  // The decision of the press in flight, or of the one that was sent.
  const [picked, setPicked] = useState<Decision | null>(null)
  const [online, setOnline] = useState(true)

  // A new question starts clean; the outcome of the last one stays on screen
  // until then, so "sent" or "no longer open" is still readable after the
  // refetch that follows every press.
  const [noteFor, setNoteFor] = useState(marker?.id)
  if (marker && marker.id !== noteFor) {
    setNoteFor(marker.id)
    setNote(null)
    setPicked(null)
  }

  useEffect(() => socket.onAgent(setOnline), [socket])

  async function deliver(decision: Decision) {
    if (inFlight.current || !marker) return
    inFlight.current = true
    setBusy(true)
    setNote(null)
    setPicked(decision)
    let sent = false
    const { id, generation } = session
    const markerId = marker.id
    try {
      const out = await decideAnswer(socket, session, markerId, () => answer(id, {
        marker_id: markerId, decision, generation,
      }))
      if (out.sent) {
        sent = true
        setNote({ tone: 'idle', text: `${label(decision, session.agent)} - sent` })
      } else {
        setNote(out.note)
      }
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
      {offer.buttons.length > 0 && shown && (
        // Keyed by the marker: a new request starts clamped. The answer card is raised, so a
        // code fill inside it is the card plane, not the well (DESIGN.md 2.3).
        <div key={marker?.id} data-request-details className="min-w-0 [--well:var(--card)]">
          {shown}
        </div>
      )}
      {offer.buttons.length > 0 && (
        // A column: full width on a phone, where a thumb wants a whole row
        // per answer; right-aligned at the buttons' own width from md, as
        // Happy lays its footer out on a tablet.
        <div className="flex flex-col gap-2 md:items-end">
          {offer.buttons.map((button) => {
            const isPicked = picked === button.decision
            return (
              <Button
                key={button.decision}
                variant="quiet"
                disabled={disabled}
                data-picked={isPicked || undefined}
                className={cn(
                  // On the raised answer card the hover is the plane below it,
                  // as the picked fill is: `--well` is raised's own value in dark.
                  'w-full justify-start gap-3 px-3 text-left hover:bg-card md:w-auto md:max-w-full',
                  isPicked && 'bg-card disabled:opacity-100',
                  picked !== null && !isPicked && 'opacity-50',
                )}
                onClick={() => { void deliver(button.decision) }}
              >
                <span className="min-w-0 break-words">{label(button.decision, session.agent)}</span>
                {isPicked && <Check aria-hidden="true" strokeWidth={1.75} className="ml-auto shrink-0" />}
              </Button>
            )
          })}
        </div>
      )}
      {note && <Notice tone={note.tone}>{note.text}</Notice>}
    </div>
  )
}
