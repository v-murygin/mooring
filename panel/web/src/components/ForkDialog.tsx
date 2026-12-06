import { useId, useState } from 'react'
import type * as React from 'react'
import { useNavigate } from 'react-router-dom'

import { listMachines } from '@/api/machines'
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
import { effortsFor, fitEffort, modelChoices, modelsFor, pickModel } from '@/lib/agentModels'
import { agentEntry, defaultMode, modeChoices } from '@/lib/agents'
import { DEFAULT_EFFORT, modeLabel } from '@/lib/sessionOptions'
import { errorText } from '@/lib/utils'
import { usePoll } from '@/usePoll'

/** Fork a session: a new session of the same agent on the same machine continues a
 *  copy of its conversation; the source is not touched. Model, effort and
 *  mode are preset from the source; the Mac's default model stands in for a
 *  source model the Mac does not offer, the agent's default mode and high effort for
 *  what it lacks. The models, efforts and modes are the agent's on the Mac, read here,
 *  and a model without efforts has no effort choice. The body names no agent: core takes
 *  the source's.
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
  const { data: machines } = usePoll(listMachines)
  const machine = machines?.find((m) => m.id === session.machine_id) ?? null
  const agent = session.agent
  const entry = agentEntry(machine, agent)
  const [picked, setModel] = useState<string | null>(session.model)
  const model = pickModel(machine, agent, picked) ?? ''
  const efforts = effortsFor(machine, agent, model)
  const [chosenEffort, setEffort] = useState(session.effort ?? DEFAULT_EFFORT)
  const effort = fitEffort(efforts, chosenEffort)
  const [chosenMode, setMode] = useState(session.permission_mode)
  // the agent's own default stands in until the Mac's list is read
  const mode = chosenMode ?? defaultMode(agent, entry)
  const [message, setMessage] = useState('')
  const [worktree, setWorktree] = useState(false)
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  const ids = { model: useId(), effort: useId(), mode: useId(), message: useId() }

  async function submit(e: React.FormEvent) {
    e.preventDefault()
    if (!model) return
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
              {modelChoices(modelsFor(machine, agent), model).map((m) => <option key={m.value} value={m.value}>{m.label}</option>)}
            </NativeSelect>
          </Field>
          {efforts.length > 0 && (
            <Field label="Effort" htmlFor={ids.effort}>
              <NativeSelect id={ids.effort} value={effort} onChange={(e) => setEffort(e.target.value)}>
                {efforts.map((m) => <option key={m} value={m}>{m}</option>)}
              </NativeSelect>
            </Field>
          )}
          <Field label="Permission mode" htmlFor={ids.mode}>
            <NativeSelect id={ids.mode} value={mode} onChange={(e) => setMode(e.target.value)}>
              {modeChoices(entry, mode).map((m) => <option key={m} value={m}>{modeLabel(m)}</option>)}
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
            <Button type="submit" disabled={busy || !model}>{busy ? 'Starting...' : 'Start'}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
