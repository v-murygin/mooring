import { useId, useState } from 'react'
import type * as React from 'react'

import {
  commandOutcomeText, resumeSession, stopSession, waitForCommand,
  type ResumeBody, type SessionDetail, type SessionRow,
} from '@/api/sessions'
import type { Machine } from '@/api/machines'
import { AccountSelect, AccountSwitch } from '@/components/AccountSwitch'
import { Age } from '@/components/Age'
import { Confirm } from '@/components/Confirm'
import { Field } from '@/components/Field'
import { Notice } from '@/components/Notice'
import { PageHeader } from '@/components/PageShell'
import { StatusChip } from '@/components/StatusChip'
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

/** The `outline` draw in the destructive hue (DESIGN.md 3.1): a button you must
 *  not press by accident, not one you are steered towards. */
const DESTRUCTIVE_OUTLINE = 'border-destructive/70 text-destructive hover:bg-destructive/10'

/** A session's name: its title, or its tmux name when it has none. */
export function sessionTitle(row: Pick<SessionRow, 'id' | 'title'>): string {
  return row.title || `cs-${row.id}`
}

/** `meta.label` when the session set one (`wm meta`), else the folder's name. */
export function projectName(row: Pick<SessionRow, 'meta' | 'cwd'>): string {
  const label = row.meta?.label
  if (typeof label === 'string' && label.trim()) return label
  const parts = row.cwd.replace(/\/+$/, '').split('/')
  return parts[parts.length - 1] || row.cwd
}

export function modelEffort(row: Pick<SessionRow, 'model' | 'effort'>): string {
  return `${row.model ?? '-'} / ${row.effort ?? '-'}`
}

/** A native select drawn with `ui/select`'s trigger classes. Native, because a
 *  short known list needs no portal, and because Radix Select does not answer
 *  `fireEvent.change` (DESIGN.md 7.2). */
export function NativeSelect({ className, ...props }: React.ComponentProps<'select'>) {
  return (
    <select
      className={cn(
        'flex h-9 w-full items-center rounded-md border border-input bg-transparent px-3 py-2 text-base shadow-sm focus:outline-none focus:ring-1 focus:ring-ring disabled:cursor-not-allowed disabled:opacity-50 md:text-sm',
        className,
      )}
      {...props}
    />
  )
}

function failure(err: unknown): string {
  return err instanceof Error && err.message ? err.message : 'core did not answer'
}

type Session = SessionDetail['session']

/** The top of the Session screen: the one `h1`, the fields, and the actions
 *  that change the session as a whole. Stop and Resume each wait for the
 *  machine to answer the command, so an expired or failed one is said, not
 *  hidden (spec 7: an expired stop says the machine is unreachable). */
export function SessionHeader({ detail, machine, onChanged }: {
  detail: SessionDetail
  machine: Machine | null
  onChanged: () => void
}) {
  const s = detail.session
  const [confirmStop, setConfirmStop] = useState(false)
  const [resuming, setResuming] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const [outcome, setOutcome] = useState<string | null>(null)
  const ended = s.state === 'ended'
  const external = s.origin === 'external'

  async function follow(verb: string, start: () => Promise<{ command_id: string }>) {
    setOutcome(null)
    setBusy(`${verb}...`)
    try {
      const { command_id } = await start()
      const status = await waitForCommand(command_id)
      const text = commandOutcomeText(s.machine_name, status)
      if (text) setOutcome(text)
      else if (status.status !== 'done') {
        setOutcome(`${s.machine_name} has not confirmed it yet`)
      }
    } catch (err) {
      setOutcome(failure(err))
    } finally {
      setBusy(null)
      onChanged()
    }
  }

  return (
    <div className="space-y-4">
      <PageHeader
        title={sessionTitle(s)}
        back={{ to: '/', label: 'Sessions' }}
        meta={<span className="machine text-meta text-muted-foreground">cs-{s.id}</span>}
      >
        <StatusChip status={s.display_state} />
      </PageHeader>

      <dl className="grid grid-cols-[auto_minmax(0,1fr)] gap-x-4 gap-y-2 text-body">
        <Row label="Origin"><span className="machine">{s.origin}</span></Row>
        <Row label="Machine">
          <span className="machine">{s.machine_name}</span>
          {!s.online && <span className={cn('ml-2', toneText.warn)}>offline</span>}
        </Row>
        <Row label="Account">
          {s.account === null
            ? <span className="text-subtle">-</span>
            : <span className="machine">#{s.account}</span>}
        </Row>
        <Row label="Project">{projectName(s)}</Row>
        <Row label="Folder"><span className="machine break-all">{s.cwd}</span></Row>
        <Row label="Model"><span className="machine">{modelEffort(s)}</span></Row>
        <Row label="Permission mode"><span className="machine">{s.permission_mode ?? '-'}</span></Row>
        <Row label="Generation"><span className="machine">{s.generation}</span></Row>
        <Row label="Started"><Age iso={s.created_at} /></Row>
        <Row label="Last activity"><Age iso={s.last_activity_at} /></Row>
        {ended && s.end_reason && (
          <Row label="Ended"><span className="machine">{s.end_reason}</span></Row>
        )}
      </dl>

      <div className="flex flex-wrap gap-3">
        {!ended && !external && (
          <Button
            variant="outline"
            className={DESTRUCTIVE_OUTLINE}
            disabled={busy !== null}
            onClick={() => setConfirmStop(true)}
          >
            Stop session
          </Button>
        )}
        {ended && (
          <Button variant="outline" disabled={busy !== null} onClick={() => setResuming(true)}>
            {external ? 'Resume in platform' : 'Resume'}
          </Button>
        )}
      </div>
      {machine && <AccountSwitch machine={machine} onSwitched={onChanged} />}
      {busy && <p className={cn('text-body', toneText.running)}>{busy}</p>}
      {outcome && <Notice>{outcome}</Notice>}

      {confirmStop && (
        <Confirm
          title={`Stop ${sessionTitle(s)}?`}
          detail={`Ends the Claude Code session in cs-${s.id} on ${s.machine_name}. Resume starts it again.`}
          confirmLabel="Stop"
          destructive
          onConfirm={() => {
            setConfirmStop(false)
            void follow('Stopping', () => stopSession(s.id))
          }}
          onCancel={() => setConfirmStop(false)}
        />
      )}
      {resuming && (
        <ResumeDialog
          session={s}
          machine={machine}
          title={external ? 'Resume in platform' : 'Resume'}
          onCancel={() => setResuming(false)}
          onSubmit={(body) => {
            setResuming(false)
            void follow('Resuming', () => resumeSession(s.id, body))
          }}
        />
      )}
    </div>
  )
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <>
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
    </>
  )
}

function withCurrent(options: string[], current: string | null): string[] {
  return current && !options.includes(current) ? [current, ...options] : options
}

/** Model, effort and permission mode preset from the row and always sent:
 *  core refuses to resume a `local` or `external` row without them. An
 *  external row has none of its own, so the panel's defaults stand in. */
function ResumeDialog({ session, machine, title, onCancel, onSubmit }: {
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
