import { useId, useState } from 'react'
import type * as React from 'react'
import { useNavigate } from 'react-router-dom'

import { createSession, type NewSessionBody, type SessionRow } from '@/api/sessions'
import { Field } from '@/components/Field'
import { Notice } from '@/components/Notice'
import { NativeSelect } from '@/components/SessionHeader'
import { Button } from '@/components/ui/button'
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog'
import { Textarea } from '@/components/ui/textarea'
import { WorktreeSwitch } from '@/components/WorktreeSwitch'
import { DEFAULT_OPTIONS, EFFORTS, MODELS, PERMISSION_MODES, withCurrent } from '@/lib/sessionOptions'
import { errorText } from '@/lib/utils'

/** Fork a session: a new session on the same machine continues a
 *  copy of its conversation; the source is not touched. Model, effort and
 *  mode are preset from the source, the panel's defaults where it has none.
 *  core takes the folder and the conversation from the source row (the `cwd`
 *  sent is ignored there) and names the fork "<title> (fork)". On success the
 *  new session opens; a refusal is core's text, in the dialog. With `forkAt`, the
 *  `uuid` of one of the owner's prompts (chat's "Fork from here"), the copy ends with
 *  that prompt's turn; only the uuid goes to core, never the prompt's text. */
export function ForkDialog({ session, forkAt, onCancel }: {
  session: SessionRow
  forkAt?: string
  onCancel: () => void
}) {
  const navigate = useNavigate()
  const [model, setModel] = useState(session.model ?? DEFAULT_OPTIONS.model)
  const [effort, setEffort] = useState(session.effort ?? DEFAULT_OPTIONS.effort)
  const [mode, setMode] = useState(session.permission_mode ?? DEFAULT_OPTIONS.permission_mode)
  const [message, setMessage] = useState('')
  const [worktree, setWorktree] = useState(false)
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  const ids = { model: useId(), effort: useId(), mode: useId(), message: useId() }

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    setBusy(true)
    setRefusal(null)
    const body: NewSessionBody = {
      machine_id: session.machine_id, cwd: session.cwd, fork_from: session.id,
      model, effort, permission_mode: mode,
    }
    if (forkAt) body.fork_at = forkAt
    if (message.trim()) body.prompt = message
    if (worktree) body.worktree = true
    try {
      const { session_id } = await createSession(body)
      navigate(`/sessions/${session_id}`)
    } catch (err) {
      setRefusal(errorText(err, 'The fork was not started'))
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open) onCancel() }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{forkAt ? `Fork cs-${session.id} from this message` : `Fork cs-${session.id}`}</DialogTitle>
          <DialogDescription>
            {forkAt
              ? 'A new session continues a copy of this conversation up to this message and its answer. The original is not changed.'
              : 'A new session continues a copy of this conversation. The original is not changed.'}
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <Field label="Message" htmlFor={ids.message} hint="Optional. Sent as the fork's first prompt.">
            <Textarea id={ids.message} value={message} rows={3} onChange={(e) => setMessage(e.target.value)} />
          </Field>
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
          <WorktreeSwitch
            checked={worktree}
            onChange={setWorktree}
            className="rounded-md focus-visible:ring-2 focus-visible:ring-ring"
          />
          {refusal && <Notice>{refusal}</Notice>}
          <DialogFooter>
            <Button variant="ghost" type="button" onClick={onCancel}>Cancel</Button>
            <Button type="submit" disabled={busy}>{busy ? 'Starting...' : 'Start'}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
