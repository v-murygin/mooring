import { useId, useState } from 'react'
import type * as React from 'react'

import {
  archiveSession, unarchiveSession, type ResumeBody, type SessionDetail, type SessionRow,
} from '@/api/sessions'
import type { Machine } from '@/api/machines'
import { AccountSelect } from '@/components/AccountSwitch'
import { Field } from '@/components/Field'
import { Notice } from '@/components/Notice'
import { NativeSelect, sessionTitle } from '@/components/SessionHeader'
import { Button } from '@/components/ui/button'
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog'
import { Textarea } from '@/components/ui/textarea'
import { DEFAULT_OPTIONS, EFFORTS, MODELS, PERMISSION_MODES, withCurrent } from '@/lib/sessionOptions'
import { toneText } from '@/lib/tone'
import { cn, errorText } from '@/lib/utils'


type Session = SessionDetail['session']

/** Where a command's follow-up is said: the waiting word, then the outcome. */
export function CommandNote({ busy, outcome, className }: {
  busy: string | null
  outcome: string | null
  className?: string
}) {
  if (!busy && !outcome) return null
  return (
    <div className={cn('flex flex-col gap-2', className)}>
      {busy && <p className={cn('text-body', toneText.running)}>{busy}</p>}
      {outcome && <Notice>{outcome}</Notice>}
    </div>
  )
}

/** Model, effort and permission mode preset from the row and always sent:
 *  core refuses to resume a `local` or `external` row without them. An
 *  external row has none of its own, so the panel's defaults stand in. */
export function ResumeDialog({ session, machine, title, onCancel, onSubmit }: {
  session: Session
  machine: Machine | null
  title: string
  onCancel: () => void
  onSubmit: (body: ResumeBody) => void
}) {
  const [model, setModel] = useState(session.model ?? DEFAULT_OPTIONS.model)
  const [effort, setEffort] = useState(session.effort ?? DEFAULT_OPTIONS.effort)
  const [mode, setMode] = useState(session.permission_mode ?? DEFAULT_OPTIONS.permission_mode)
  const [message, setMessage] = useState('')
  const [account, setAccount] = useState<number | null>(null)
  const ids = { model: useId(), effort: useId(), mode: useId(), message: useId() }
  const active = machine?.accounts?.active ?? null

  function submit(e: React.FormEvent) {
    e.preventDefault()
    const body: ResumeBody = { model, effort, permission_mode: mode }
    if (message.trim()) body.message = message
    if (account !== null && account !== active) body.switch_to = account
    onSubmit(body)
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open) onCancel() }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title} {sessionTitle(session)}</DialogTitle>
          <DialogDescription>
            Starts a new generation in the same folder on {session.machine_name}.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <Field label="Model" htmlFor={ids.model}>
            <NativeSelect id={ids.model} value={model} onChange={(e) => setModel(e.target.value)}>
              {withCurrent(MODELS, session.model).map((m) => <option key={m} value={m}>{m}</option>)}
            </NativeSelect>
          </Field>
          <Field label="Effort" htmlFor={ids.effort}>
            <NativeSelect id={ids.effort} value={effort} onChange={(e) => setEffort(e.target.value)}>
              {withCurrent(EFFORTS, session.effort).map((m) => <option key={m} value={m}>{m}</option>)}
            </NativeSelect>
          </Field>
          <Field label="Permission mode" htmlFor={ids.mode}>
            <NativeSelect id={ids.mode} value={mode} onChange={(e) => setMode(e.target.value)}>
              {withCurrent(PERMISSION_MODES, session.permission_mode)
                .map((m) => <option key={m} value={m}>{m}</option>)}
            </NativeSelect>
          </Field>
          {machine && <AccountSelect machine={machine} value={account} onChange={setAccount} />}
          <Field label="Message" htmlFor={ids.message} hint="Optional. Sent as the first prompt.">
            <Textarea
              id={ids.message}
              value={message}
              rows={3}
              onChange={(e) => setMessage(e.target.value)}
            />
          </Field>
          <DialogFooter>
            <Button variant="ghost" type="button" onClick={onCancel}>Cancel</Button>
            <Button type="submit">Resume session</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** More of the ended dock's actions, beside Resume: the quiet Archive button
 *  (spec P9), Unarchive once archived. `onChanged` refreshes the screen
 *  after one. A refusal is core's text, said beside the button. */
export function EndedDockExtras({ session, onChanged }: { session: SessionRow; onChanged: () => void }) {
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  const archived = Boolean(session.archived_at)

  async function press() {
    setBusy(true)
    setRefusal(null)
    try {
      await (archived ? unarchiveSession(session.id) : archiveSession(session.id))
    } catch (err) {
      setRefusal(errorText(err, 'core did not answer'))
    } finally {
      setBusy(false)
      onChanged()
    }
  }

  return (
    <>
      <Button variant="quiet" className="min-h-10 shrink-0 rounded-full px-4" disabled={busy} onClick={() => void press()}>
        {archived ? 'Unarchive' : 'Archive'}
      </Button>
      {refusal && <p role="alert" className={cn('min-w-0 text-meta', toneText.bad)}>{refusal}</p>}
    </>
  )
}
