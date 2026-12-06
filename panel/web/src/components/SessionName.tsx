import { Pencil } from 'lucide-react'
import { useEffect, useId, useRef, useState, type FormEvent } from 'react'

import { renameSession, type SessionRow } from '@/api/sessions'
import { sessionTitle } from '@/components/SessionHeader'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { errorText } from '@/lib/utils'

/** Session info's name: the session's shown name with a Rename key beside it. Rename swaps
 *  it for an inline form, as a machine's name does: Enter saves, Esc cancels. An empty name
 *  saves as none, so the agent's own name (or `cs-N`) shows again; "Use the agent's name"
 *  does the same in one press while the owner's name is set. core's refusal reads under the
 *  field, and the focus goes back to Rename either way out. */
export function SessionName({ session, onRenamed }: {
  session: Pick<SessionRow, 'id' | 'title' | 'agent_title'>
  onRenamed: () => unknown
}) {
  const shown = sessionTitle(session)
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState(session.title ?? '')
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  const renameButton = useRef<HTMLButtonElement>(null)
  const returnFocus = useRef(false)
  const errorId = useId()

  useEffect(() => {
    if (!editing && returnFocus.current) {
      returnFocus.current = false
      renameButton.current?.focus()
    }
  }, [editing])

  const trimmed = name.trim()
  const changed = trimmed !== (session.title ?? session.agent_title ?? '')

  function close() {
    returnFocus.current = true
    setEditing(false)
    setRefusal(null)
  }

  async function save(title: string | null) {
    if (busy) return
    setBusy(true)
    setRefusal(null)
    try {
      await renameSession(session.id, title)
      await onRenamed()
      close()
    } catch (err) {
      setRefusal(errorText(err, 'The session was not renamed'))
    } finally {
      setBusy(false)
    }
  }

  function submit(e: FormEvent) {
    e.preventDefault()
    if (changed) void save(trimmed || null)
  }

  if (!editing) {
    return (
      <div className="flex min-w-0 max-w-full items-center justify-center gap-1">
        <p className="min-w-0 break-words text-lead font-semibold text-balance">{shown}</p>
        <Button ref={renameButton} variant="ghost" size="icon" aria-label="Rename" title="Rename"
          className="size-8 shrink-0 rounded-full text-muted-foreground hover:text-foreground coarse:size-11"
          onClick={() => { setName(session.title ?? session.agent_title ?? ''); setEditing(true) }}>
          <Pencil aria-hidden="true" strokeWidth={1.75} className="size-4" />
        </Button>
      </div>
    )
  }

  return (
    <form className="flex w-full flex-col items-center gap-2" onSubmit={submit}>
      <Input aria-label="Session name" className="w-full max-w-sm text-center" value={name}
        placeholder={session.agent_title ?? `cs-${session.id}`}
        autoComplete="off" autoFocus maxLength={120}
        aria-invalid={refusal ? true : undefined}
        aria-describedby={refusal ? errorId : undefined}
        onChange={(e) => setName(e.target.value)}
        onKeyDown={(e) => { if (e.key === 'Escape') close() }} />
      <div className="flex flex-wrap justify-center gap-2">
        <Button type="submit" size="sm" disabled={!changed || busy}>Save</Button>
        {session.title && (
          <Button type="button" variant="ghost" size="sm" disabled={busy} onClick={() => void save(null)}>
            Use the agent's name
          </Button>
        )}
        <Button type="button" variant="ghost" size="sm" onClick={close}>Cancel</Button>
      </div>
      {refusal && <p id={errorId} role="alert" className="text-meta text-st-warn">{refusal}</p>}
    </form>
  )
}
