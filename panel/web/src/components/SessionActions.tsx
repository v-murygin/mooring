import { useId, useState } from 'react'
import type * as React from 'react'
import { Gauge } from 'lucide-react'

import type { ResumeBody, SessionDetail, SessionRow } from '@/api/sessions'
import { accountLabel, type Machine } from '@/api/machines'
import { AccountSelect, AccountSwitch } from '@/components/AccountSwitch'
import { Confirm } from '@/components/Confirm'
import { Field } from '@/components/Field'
import { Notice } from '@/components/Notice'
import { NativeSelect, sessionTitle } from '@/components/SessionHeader'
import { Button } from '@/components/ui/button'
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog'
import { Textarea } from '@/components/ui/textarea'
import { useArchiveToggle } from '@/components/useArchiveToggle'
import { effortsFor, fitEffort, modelChoices, modelsFor, pickModel } from '@/lib/agentModels'
import {
  accountsOf, activeAccount, agentEntry, agentLabel, defaultMode, hasAccountChoice, modeChoices, showsAccountChoice, switchesAccounts,
} from '@/lib/agents'
import { restartSession } from '@/lib/modelRestart'
import { DEFAULT_EFFORT, modeLabel } from '@/lib/sessionOptions'
import { toneText } from '@/lib/tone'
import { cn } from '@/lib/utils'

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

/** Where Continue in panel stops a hand-started session: its app, from `runs_in`. An
 *  unknown one reads as the terminal. */
function stopsIn(runsIn: SessionDetail['session']['runs_in']): string {
  if (runsIn === 'desktop') return 'in Claude Code Desktop'
  if (runsIn === 'ide') return 'in your IDE'
  return 'in your terminal'
}

/** Model, effort and permission mode preset from the row and always sent:
 *  core refuses to resume an `external` row without them. The models, efforts, modes and
 *  accounts are those of the session's agent on the Mac; its default model stands in for a
 *  model the row lacks or the Mac does not offer, the agent's default mode for a row without
 *  one, high for a row without an effort. A model without efforts has no effort choice. The
 *  account choice starts at the session's pin and is always sent: a number pins it there,
 *  null runs it on the agent's active account.
 *  On a live `external` row (Continue in panel) a line says the hand-started process stops
 *  first, and where it runs; the submit button then reads "Continue in panel". */
export function ResumeDialog({ session, machine, title, onCancel, onSubmit }: {
  session: Session
  machine: Machine | null
  title: string
  onCancel: () => void
  onSubmit: (body: ResumeBody) => void
}) {
  const agent = session.agent
  const entry = agentEntry(machine, agent)
  const [picked, setModel] = useState<string | null>(session.model)
  const model = pickModel(machine, agent, picked) ?? ''
  const efforts = effortsFor(machine, agent, model)
  const [chosenEffort, setEffort] = useState(session.effort ?? DEFAULT_EFFORT)
  const effort = fitEffort(efforts, chosenEffort)
  const [mode, setMode] = useState(session.permission_mode ?? defaultMode(agent, entry))
  const [message, setMessage] = useState('')
  const [account, setAccount] = useState<number | null>(session.account)
  const ids = { model: useId(), effort: useId(), mode: useId(), message: useId() }
  const external = session.origin === 'external'
  const stopsLive = external && session.state !== 'ended'

  function submit(e: React.FormEvent) {
    e.preventDefault()
    if (!model) return
    const body: ResumeBody = { model, effort, permission_mode: mode, account }
    if (message.trim()) body.message = message
    onSubmit(body)
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open) onCancel() }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{title} {sessionTitle(session)}</DialogTitle>
          <DialogDescription>
            Starts a new generation in the same folder on {session.machine_name}.
            {stopsLive && (
              <span className="mt-1 block">{`Stops it ${stopsIn(session.runs_in)} on ${session.machine_name}`}</span>
            )}
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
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
          {machine && showsAccountChoice(machine, agent, account) && <AccountSelect machine={machine} agent={agent} value={account} onChange={setAccount} />}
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
            <Button type="submit" disabled={!model}>{external ? 'Continue in panel' : 'Resume session'}</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}

/** The paused notice of a session at the usage limit (`last_error` `usage_limit`), with a
 *  "Continue as" for each other account of its agent on the Mac. A Claude session on the
 *  Mac's active account switches the Mac (`AccountSwitch`, with its warning about the Mac's
 *  other sessions), then says to send a message to go on. A pinned session, and a session of
 *  an agent whose accounts the Mac does not switch, cannot change account while it runs:
 *  after a confirmation it restarts through `lib/modelRestart` with that `account`, as an
 *  effort change does. */
export function PausedNotice({ session, machine, onChanged }: {
  session: Session
  machine: Machine
  onChanged: () => unknown
}) {
  const headingId = useId()
  const [switched, setSwitched] = useState<number | null>(null)
  const [restartAs, setRestartAs] = useState<number | null>(null)
  const agent = session.agent
  const active = activeAccount(machine, agent)
  if (!active || !hasAccountChoice(machine, agent)) return null
  const accounts = accountsOf(machine, agent)
  const pinned = session.account
  const others = accounts.filter((a) => a.id !== (pinned ?? active.id) && a.signed_in)
  if (others.length === 0) return null
  // The Mac's switch is cswap's: only an unpinned Claude session goes on by switching it.
  const switching = pinned === null && switchesAccounts(agent)
  const named = (n: number) => {
    const found = accounts.find((a) => a.id === n)
    return found ? accountLabel(found) : `#${n}`
  }

  function restart(account: number) {
    setRestartAs(null)
    void restartSession(session.id, session.machine_name, {
      model: session.model ?? undefined, effort: session.effort ?? undefined,
      permission_mode: session.permission_mode ?? undefined, account,
    }, `Restarting as #${account}...`)
  }

  return (
    <section aria-labelledby={headingId} className="flex flex-col gap-2 rounded-lg border border-border bg-raised p-3">
      <h2 id={headingId} className={cn('inline-flex items-center gap-2 text-meta font-semibold', toneText.warn)}>
        <Gauge aria-hidden="true" strokeWidth={1.75} className="size-4 shrink-0" />
        Usage limit reached
      </h2>
      <p className="text-body text-muted-foreground">
        {switching
          ? `Paused on ${machine.name}'s active account. Switch the Mac to another account to go on.`
          : pinned === null
            ? `Paused on ${machine.name}'s active ${agentLabel(agent)} account. Restart it on another account to go on.`
            : `Paused on #${pinned}, which this session is pinned to. Restart it on another account to go on.`}
      </p>
      {switching ? (
        <>
          <AccountSwitch machine={machine} agent={agent} verb="Continue as"
            onSwitched={(account) => { setSwitched(account); void onChanged() }} />
          {switched !== null && (
            <Notice tone="idle">{`${machine.name} is on #${switched} now - send a message to go on`}</Notice>
          )}
        </>
      ) : (
        <div className="flex flex-wrap gap-2">
          {others.map((a) => (
            <Button key={a.id} variant="outline" onClick={() => setRestartAs(a.id)}>
              Continue as {accountLabel(a)}
            </Button>
          ))}
        </div>
      )}
      {restartAs !== null && (
        <Confirm
          title={`Restart cs-${session.id} as #${restartAs}?`}
          detail={`It stops and resumes the same conversation on ${named(restartAs)}, pinned there. The next reply reads the whole conversation again, so it is slower.`}
          confirmLabel="Restart"
          onConfirm={() => restart(restartAs)}
          onCancel={() => setRestartAs(null)}
        />
      )}
    </section>
  )
}

/** More of the ended dock's actions, beside Resume: the quiet Archive button,
 *  Unarchive once archived. It shares `useArchiveToggle` with
 *  Session info, so `onChanged` refreshes the screen after one and both say
 *  the same. A refusal is core's text, said beside the button. */
export function EndedDockExtras({ session, onChanged }: { session: SessionRow; onChanged: () => unknown }) {
  const { archived, busy, refusal, toggle } = useArchiveToggle(session, onChanged)

  return (
    <>
      <Button variant="quiet" className="min-h-10 shrink-0 rounded-full px-4" disabled={busy} onClick={() => void toggle()}>
        {archived ? 'Unarchive' : 'Archive'}
      </Button>
      {refusal && <p role="alert" className={cn('min-w-0 text-meta', toneText.bad)}>{refusal}</p>}
    </>
  )
}
