import type * as React from 'react'
import { useId, useState } from 'react'
import { Link } from 'react-router-dom'

import { listMachines } from '@/api/machines'
import { listSessions, type SessionFilter, type SessionOrigin, type SessionRow } from '@/api/sessions'
import { Age } from '@/components/Age'
import { Banner } from '@/components/Banner'
import { EmptyState } from '@/components/EmptyState'
import { Field } from '@/components/Field'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { PageHeader, PageShell } from '@/components/PageShell'
import { modelEffort, NativeSelect, projectName, sessionTitle } from '@/components/SessionHeader'
import { StatusChip } from '@/components/StatusChip'
import { PanelCard } from '@/components/Surface'
import { Toggle } from '@/components/Toggle'
import { statusTone } from '@/lib/tone'
import { usePoll } from '@/usePoll'

type View = NonNullable<SessionFilter['view']>

const VIEWS: { value: View; label: string }[] = [
  { value: 'active', label: 'Active' },
  { value: 'ended', label: 'Ended' },
  { value: 'all', label: 'All' },
]
const STATES = ['starting', 'running', 'needs_input', 'idle', 'ended']
const ORIGINS: SessionOrigin[] = ['platform', 'local', 'external']

/** Every session on every machine, newest activity first (spec 11.1). The
 *  filters are core's own query (`GET /api/sessions`), so the list is what
 *  core says matches, never a filter applied to a partial page here. */
export function Sessions() {
  const [view, setView] = useState<View>('active')
  const [machineId, setMachineId] = useState('')
  const [state, setState] = useState('')
  const [origin, setOrigin] = useState('')
  const ids = { machine: useId(), state: useId(), origin: useId() }

  const filter: SessionFilter = { view }
  if (machineId) filter.machine_id = Number(machineId)
  if (state) filter.state = state
  if (origin) filter.origin = origin as SessionOrigin

  const sessions = usePoll(() => listSessions(filter), [view, machineId, state, origin])
  const machines = usePoll(listMachines)

  return (
    <PageShell>
      <div className="space-y-6">
        <PageHeader title="Sessions" titleHidden />
        <div className="space-y-3">
          <div className="flex flex-wrap gap-2" role="group" aria-label="Sessions to show">
            {VIEWS.map((v) => (
              <Toggle key={v.value} pressed={view === v.value} onToggle={() => setView(v.value)}>
                {v.label}
              </Toggle>
            ))}
          </div>
          <div className="grid grid-cols-1 gap-3 sm:grid-cols-3">
            <Field label="Machine" htmlFor={ids.machine}>
              <NativeSelect
                id={ids.machine}
                value={machineId}
                onChange={(e) => setMachineId(e.target.value)}
              >
                <option value="">Any machine</option>
                {(machines.data ?? []).map((m) => (
                  <option key={m.id} value={String(m.id)}>{m.name}</option>
                ))}
              </NativeSelect>
            </Field>
            <Field label="Status" htmlFor={ids.state}>
              <NativeSelect id={ids.state} value={state} onChange={(e) => setState(e.target.value)}>
                <option value="">Any status</option>
                {STATES.map((s) => <option key={s} value={s}>{s}</option>)}
              </NativeSelect>
            </Field>
            <Field label="Origin" htmlFor={ids.origin}>
              <NativeSelect id={ids.origin} value={origin} onChange={(e) => setOrigin(e.target.value)}>
                <option value="">Any origin</option>
                {ORIGINS.map((o) => <option key={o} value={o}>{o}</option>)}
              </NativeSelect>
            </Field>
          </div>
        </div>
        <SessionList poll={sessions} />
      </div>
    </PageShell>
  )
}

function SessionList({ poll }: {
  poll: { data: SessionRow[] | null; error: Error | null; stale: boolean }
}) {
  if (poll.data === null) {
    if (poll.error) return <Notice>{poll.error.message || 'core did not answer'}</Notice>
    return <Loading level="block" what="Loading sessions" />
  }
  return (
    <div className="space-y-3">
      {poll.stale && <Banner kind="stale" />}
      {poll.data.length === 0 ? (
        <EmptyState>No sessions match.</EmptyState>
      ) : (
        <ul className="space-y-2">
          {poll.data.map((row) => <SessionItem key={row.id} row={row} />)}
        </ul>
      )}
    </div>
  )
}

/** One session: name and state on the first line, the rest as a wrapping
 *  row of labelled values, so a phone stacks them and never scrolls sideways. */
function SessionItem({ row }: { row: SessionRow }) {
  return (
    <PanelCard as="li" tone={statusTone(row.display_state)} className="space-y-2">
      <div className="flex min-w-0 flex-wrap items-center gap-x-3 gap-y-1">
        <Link
          to={`/sessions/${row.id}`}
          className="min-w-0 break-words text-lead underline underline-offset-2 hover:text-foreground"
        >
          {sessionTitle(row)}
        </Link>
        <StatusChip status={row.display_state} />
      </div>
      <dl className="flex flex-wrap gap-x-4 gap-y-1 text-meta">
        <Item label="Project"><span className="break-all">{projectName(row)}</span></Item>
        <Item label="Origin"><span className="machine">{row.origin}</span></Item>
        <Item label="Machine"><span className="machine">{row.machine_name}</span></Item>
        <Item label="Account">
          {row.account === null
            ? <span className="text-subtle">-</span>
            : <span className="machine">#{row.account}</span>}
        </Item>
        <Item label="Model"><span className="machine">{modelEffort(row)}</span></Item>
        <Item label="Started"><Age iso={row.created_at} /></Item>
        <Item label="Last activity"><Age iso={row.last_activity_at} /></Item>
      </dl>
    </PanelCard>
  )
}

function Item({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex min-w-0 items-baseline gap-1">
      <dt className="text-muted-foreground">{label}</dt>
      <dd className="min-w-0">{children}</dd>
    </div>
  )
}
