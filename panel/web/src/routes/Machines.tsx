import { useState } from 'react'

import { ApiError } from '@/api/client'
import { listMachines, removeMachine, renameMachine, type Account, type Machine } from '@/api/machines'
import { AccountSwitch } from '@/components/AccountSwitch'
import { AddMachine } from '@/components/AddMachine'
import { Age } from '@/components/Age'
import { Banner } from '@/components/Banner'
import { Confirm } from '@/components/Confirm'
import { EmptyState } from '@/components/EmptyState'
import { HistoryTab } from '@/components/HistoryTab'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { PageHeader, PageShell } from '@/components/PageShell'
import { SectionLabel } from '@/components/Section'
import { StateChip } from '@/components/StateChip'
import { PanelCard } from '@/components/Surface'
import { WatchdogSection } from '@/components/WatchdogSection'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { usePoll } from '@/usePoll'

/** `usage` is cswap's `{fiveHour: {pct}, sevenDay: {pct, ...}}`, or null. */
function pct(usage: Account['usage'], window: 'fiveHour' | 'sevenDay'): string {
  const value = (usage?.[window] as { pct?: unknown } | undefined)?.pct
  return typeof value === 'number' ? `${Math.round(value)}%` : '-'
}

function Accounts({ machine, onSwitched }: { machine: Machine; onSwitched: () => void }) {
  const accounts = machine.accounts
  if (!accounts) {
    return <p className="text-meta text-muted-foreground">No account report yet</p>
  }
  return (
    <div className="space-y-2">
      <SectionLabel as="h3">Accounts</SectionLabel>
      <ul className="space-y-1">
        {accounts.accounts.map((a) => (
          <li key={a.number} className="flex flex-wrap items-baseline gap-x-3 gap-y-1 text-body">
            <span className="machine">#{a.number}</span>
            <span className="machine min-w-0 break-words">{a.alias ?? a.email ?? '-'}</span>
            {a.alias && a.email && <span className="machine text-muted-foreground">{a.email}</span>}
            <span className="text-muted-foreground">5 h <span className="machine text-foreground">{pct(a.usage, 'fiveHour')}</span></span>
            <span className="text-muted-foreground">7 d <span className="machine text-foreground">{pct(a.usage, 'sevenDay')}</span></span>
            {a.active && <StateChip label="active" tone="idle" />}
          </li>
        ))}
      </ul>
      <AccountSwitch machine={machine} onSwitched={onSwitched} />
    </div>
  )
}

function MachineCard({ machine, refresh }: { machine: Machine; refresh: () => void }) {
  const [renaming, setRenaming] = useState(false)
  const [name, setName] = useState(machine.name)
  const [removing, setRemoving] = useState(false)
  const [failed, setFailed] = useState<string | null>(null)

  async function run(action: () => Promise<void>) {
    setFailed(null)
    try {
      await action()
      refresh()
    } catch (err) {
      setFailed(err instanceof Error ? err.message : 'The request failed')
    }
  }

  const auto = machine.cswap_auto === null ? '-' : machine.cswap_auto ? 'running' : 'not running'
  return (
    <PanelCard as="li" tone={machine.online ? undefined : 'warn'} className="space-y-3">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        {renaming ? (
          <form className="flex flex-wrap items-center gap-2" onSubmit={(e) => {
            e.preventDefault()
            if (!name.trim()) return
            void run(async () => { await renameMachine(machine.id, name.trim()); setRenaming(false) })
          }}>
            <Input aria-label="Machine name" className="machine w-48" value={name} autoComplete="off"
              autoCapitalize="off" spellCheck={false} onChange={(e) => setName(e.target.value)} />
            <Button type="submit" size="sm" disabled={!name.trim()}>Save</Button>
            <Button type="button" variant="ghost" size="sm"
              onClick={() => { setRenaming(false); setName(machine.name) }}>Cancel</Button>
          </form>
        ) : (
          <h2 className="machine text-lead font-medium">{machine.name}</h2>
        )}
        {machine.online
          ? <StateChip label="online" tone="good" glyph="✓" />
          : <StateChip label="offline" tone="warn" glyph="!" />}
      </div>

      {/* History is its own tab and mounts only when opened: each look makes
          the Mac read its newest transcripts. */}
      <Tabs defaultValue="details">
        <TabsList>
          <TabsTrigger value="details">Details</TabsTrigger>
          <TabsTrigger value="history">History</TabsTrigger>
        </TabsList>
        <TabsContent value="details" className="space-y-3">
          <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-body">
            <dt className="text-muted-foreground">Agent</dt>
            <dd className="machine">{machine.agent_version ?? '-'}</dd>
            <dt className="text-muted-foreground">cswap</dt>
            <dd className="machine">{machine.cswap_version ?? '-'}</dd>
            <dt className="text-muted-foreground">cswap auto</dt>
            <dd className="machine">{auto}</dd>
            <dt className="text-muted-foreground">Last heartbeat</dt>
            <dd><Age iso={machine.last_seen_at} /></dd>
            <dt className="text-muted-foreground">Sessions</dt>
            <dd className="machine">{machine.non_ended_sessions}</dd>
            <dt className="text-muted-foreground">Roots</dt>
            <dd>
              {machine.roots && machine.roots.length > 0 ? (
                <ul>{machine.roots.map((root) => <li key={root} className="machine break-words">{root}</li>)}</ul>
              ) : <span className="text-subtle">-</span>}
            </dd>
          </dl>

          <Accounts machine={machine} onSwitched={refresh} />
          {machine.has_watchdog && <WatchdogSection machine={machine} />}
        </TabsContent>
        <TabsContent value="history">
          <HistoryTab machineId={machine.id} />
        </TabsContent>
      </Tabs>

      <div className="flex flex-wrap gap-2">
        <Button variant="outline" size="sm" onClick={() => { setName(machine.name); setRenaming(true) }}>
          Rename
        </Button>
        <Button variant="destructive" size="sm" onClick={() => setRemoving(true)}>Remove</Button>
      </div>
      {failed && <Notice>{failed}</Notice>}
      {removing && (
        <Confirm
          title={`Remove ${machine.name}?`}
          detail="Removes this machine's token. Its sessions stay in the list."
          confirmLabel="Remove machine"
          destructive
          onConfirm={() => { setRemoving(false); void run(() => removeMachine(machine.id)) }}
          onCancel={() => setRemoving(false)}
        />
      )}
    </PanelCard>
  )
}

export function Machines() {
  const { data, error, stale, refresh } = usePoll(listMachines)
  const kind = error instanceof ApiError && error.status === 503 ? 'misconfigured' : 'unreachable'
  return (
    <PageShell width="wide">
      <div className="space-y-6">
        <PageHeader title="Machines">
          <AddMachine onAdded={refresh} />
        </PageHeader>
        {error && <Banner kind={data ? 'stale' : kind} />}
        {!error && stale && data && <Banner kind="stale" />}
        {!data && !error && <Loading />}
        {data && data.length === 0 && <EmptyState>No machines yet. Add one to pair it.</EmptyState>}
        {data && data.length > 0 && (
          <ul className="grid gap-4 md:grid-cols-2">
            {data.map((machine) => <MachineCard key={machine.id} machine={machine} refresh={refresh} />)}
          </ul>
        )}
      </div>
    </PageShell>
  )
}
