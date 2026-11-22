import { useId, useState } from 'react'
import type * as React from 'react'

import type { ResumeBody, SessionDetail, SessionRow } from '@/api/sessions'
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
import { toneText } from '@/lib/tone'
import { cn } from '@/lib/utils'

const MODELS = ['opus', 'fable', 'sonnet', 'haiku']
const EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max']
const PERMISSION_MODES = ['acceptEdits', 'auto', 'bypassPermissions', 'manual', 'dontAsk', 'plan']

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

function withCurrent(options: string[], current: string | null): string[] {
  return current && !options.includes(current) ? [current, ...options] : options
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
  const [model, setModel] = useState(session.model ?? 'opus')
  const [effort, setEffort] = useState(session.effort ?? 'high')
  const [mode, setMode] = useState(session.permission_mode ?? 'auto')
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
 *  (spec P9). `onChanged` refreshes the screen after one. Stub until F13
 *  fills it: it renders nothing. */
export function EndedDockExtras(_props: { session: SessionRow; onChanged: () => void }) {
  return null
}
