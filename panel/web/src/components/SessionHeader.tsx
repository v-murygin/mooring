import { useId, useState } from 'react'
import type * as React from 'react'
import { ChevronLeft, ChevronRight } from 'lucide-react'
import { Link } from 'react-router-dom'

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
import { StatusChip } from '@/components/StatusChip'
import { Button } from '@/components/ui/button'
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog'
import { Textarea } from '@/components/ui/textarea'
import { toneText } from '@/lib/tone'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { cn } from '@/lib/utils'

const MODELS = ['opus', 'fable', 'sonnet', 'haiku']
const EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max']
const PERMISSION_MODES = ['acceptEdits', 'auto', 'bypassPermissions', 'manual', 'dontAsk', 'plan']

/** From here "Session details" is the inspector column: always open. */
const INSPECTOR = '(min-width: 1280px)'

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
 *  `fireEvent.change` (DESIGN.md 7.2). 16px text, or iOS zooms on focus. */
export function NativeSelect({ className, ...props }: React.ComponentProps<'select'>) {
  return (
    <select
      className={cn(
        'flex h-10 w-full items-center rounded-md border border-input bg-transparent px-3 py-2 text-base focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background disabled:cursor-not-allowed disabled:opacity-50 coarse:h-11',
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

/** The top of the Session screen: the one `h1`, the session's details, and the
 *  actions that change the session as a whole. Stop and Resume each wait for
 *  the machine to answer the command, so an expired or failed one is said, not
 *  hidden (spec 7: an expired stop says the machine is unreachable).
 *
 *  It returns SIBLINGS, not one box, because the Session frame is a grid and
 *  each part has its own grid area there (Session.tsx names the areas):
 *  - `head`: back chevron (below 1024, where no list is beside it), title,
 *    state chip, machine, cs-id.
 *  - the actions, rendered ONCE and moved by area alone: Stop sits on the
 *    right of the header row from 768 and on the "Session details" summary
 *    row on a phone; an ended session's Resume sits on the right of the
 *    ended dock's first line. The rows they sit on keep room for them
 *    (`pr-*`; Session.tsx sizes the ended line's).
 *  - "Session details": ONE element in two placements - a collapsed native
 *    `details` under the header below 1280 (content stays in the DOM), the
 *    inspector column from 1280, always open. `children` (report, timeline)
 *    go at its end. */
export function SessionHeader({ detail, machine, onChanged, children }: {
  detail: SessionDetail
  machine: Machine | null
  onChanged: () => void
  children?: React.ReactNode
}) {
  const s = detail.session
  const [confirmStop, setConfirmStop] = useState(false)
  const [resuming, setResuming] = useState(false)
  const [busy, setBusy] = useState<string | null>(null)
  const [outcome, setOutcome] = useState<string | null>(null)
  const ended = s.state === 'ended'
  const external = s.origin === 'external'
  const stoppable = !ended && !external

  // Open from 1280, shut below it; the reader's own toggle holds until the
  // width crosses the line again (caught during render, as Disclosure does).
  const wide = useMediaQuery(INSPECTOR)
  const [open, setOpen] = useState(wide)
  const [wasWide, setWasWide] = useState(wide)
  if (wide !== wasWide) {
    setWasWide(wide)
    setOpen(wide)
  }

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
    <>
      <header className="flex min-w-0 flex-col gap-2 border-b border-border px-4 pb-3 pt-safe [grid-area:head] md:px-6">
        <div className={cn('flex min-w-0 items-center gap-1 pt-3', stoppable && 'md:pr-40')}>
          <Link
            to="/"
            className="-ml-2 inline-flex size-10 shrink-0 items-center justify-center rounded-md text-muted-foreground hover:bg-well hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring coarse:size-11 lg:hidden"
          >
            <ChevronLeft aria-hidden="true" strokeWidth={1.75} className="size-5" />
            <span className="sr-only">Sessions</span>
          </Link>
          <div className="flex min-w-0 flex-1 flex-col gap-1">
            <h1 className="truncate text-title">{sessionTitle(s)}</h1>
            <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-meta text-muted-foreground">
              <StatusChip status={s.display_state} />
              <span className="min-w-0 truncate">{s.machine_name}</span>
              <span className="machine" translate="no">cs-{s.id}</span>
            </div>
          </div>
        </div>
        {busy && <p className={cn('text-body', toneText.running)}>{busy}</p>}
        {outcome && <Notice>{outcome}</Notice>}
      </header>

      {(stoppable || ended) && (
        <div
          className={cn(
            'relative z-10 justify-self-end px-4 md:px-6',
            // In the dock it fills the dock's cell and sticks as the dock
            // does, so the two move together; the box passes clicks through.
            ended
              ? 'pointer-events-none sticky bottom-0 self-stretch pt-2 [grid-area:dock] md:static'
              : 'self-start [grid-area:details] md:pt-safe md:[grid-area:head]',
          )}
        >
          {/* Heights in rem, as the rows they sit on: the summary row and the
              ended line are min-h-12; the header row is pt-3 + title + chip line. */}
          <div className={cn('pointer-events-auto flex min-h-12 items-center gap-2', !ended && 'md:h-[4.25rem] md:pt-3')}>
            {stoppable && (
              <Button variant="destructive" size="sm" disabled={busy !== null} onClick={() => setConfirmStop(true)}>
                Stop session
              </Button>
            )}
            {ended && (
              <Button size="sm" disabled={busy !== null} onClick={() => setResuming(true)}>
                {external ? 'Resume in platform' : 'Resume'}
              </Button>
            )}
          </div>
        </div>
      )}

      <aside
        aria-label="Session details"
        className="min-h-0 min-w-0 border-b border-border [grid-area:details] xl:overflow-y-auto xl:overscroll-contain xl:border-b-0 xl:border-l xl:pt-safe xl:[grid-area:insp]"
      >
        <details open={open} onToggle={(e) => setOpen(e.currentTarget.open)} className="group">
          <summary
            // In the inspector it is a heading that is always open.
            onClick={(e) => { if (wide) e.preventDefault() }}
            tabIndex={wide ? -1 : undefined}
            className={cn(
              'flex min-h-12 cursor-pointer list-none items-center gap-2 px-4 outline-none md:px-6 xl:cursor-default [&::-webkit-details-marker]:hidden',
              'focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring',
              stoppable && 'max-md:pr-40',
            )}
          >
            <ChevronRight
              aria-hidden="true"
              strokeWidth={1.75}
              className="size-4 shrink-0 text-muted-foreground transition-transform duration-base ease-out group-open:rotate-90 xl:hidden"
            />
            <span className="shrink-0 text-body font-semibold">Session details</span>
            <span className="flex min-w-0 gap-1.5 overflow-hidden text-meta text-muted-foreground xl:hidden">
              {s.model && <span className="truncate rounded-sm bg-well px-1.5">{s.model}</span>}
              {s.account !== null && <span className="num shrink-0 rounded-sm bg-well px-1.5">#{s.account}</span>}
            </span>
          </summary>
          <div className="flex max-h-[55dvh] flex-col gap-6 overflow-y-auto overscroll-contain px-4 pb-4 md:px-6 xl:max-h-none xl:overflow-visible">
            <dl className="grid grid-cols-[auto_minmax(0,1fr)] items-baseline gap-x-4 gap-y-2 text-body">
              <Row label="Origin">{s.origin}</Row>
              <Row label="Machine">
                {s.machine_name}
                {!s.online && <span className={cn('ml-2', toneText.warn)}>offline</span>}
              </Row>
              <Row label="Account">
                {s.account === null
                  ? <span className="text-subtle">-</span>
                  : <span className="num">#{s.account}</span>}
              </Row>
              <Row label="Project">{projectName(s)}</Row>
              <Row label="Folder"><span className="machine break-all" translate="no">{s.cwd}</span></Row>
              <Row label="Model">{modelEffort(s)}</Row>
              <Row label="Permission mode">{s.permission_mode ?? '-'}</Row>
              <Row label="Generation"><span className="num">{s.generation}</span></Row>
              <Row label="Started"><Age iso={s.created_at} /></Row>
              <Row label="Last activity"><Age iso={s.last_activity_at} /></Row>
              {ended && s.end_reason && <Row label="Ended">{s.end_reason}</Row>}
            </dl>
            {machine && <AccountSwitch machine={machine} onSwitched={onChanged} />}
            {children}
          </div>
        </details>
      </aside>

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
    </>
  )
}

function Row({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <>
      <dt className="text-meta text-muted-foreground">{label}</dt>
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
