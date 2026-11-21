import { Monitor, Server, Wifi, WifiOff } from 'lucide-react'
import { useState } from 'react'

import { ApiError } from '@/api/client'
import { listMachines, removeMachine, renameMachine, type Machine } from '@/api/machines'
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
import { PanelCard, Well } from '@/components/Surface'
import { WatchdogSection } from '@/components/WatchdogSection'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { toneText } from '@/lib/tone'
import { cn } from '@/lib/utils'
import { usePoll } from '@/usePoll'

function Accounts({ machine, onSwitched }: { machine: Machine; onSwitched: () => void }) {
  if (!machine.accounts) {
    return <p className="text-meta text-muted-foreground">No account report yet</p>
  }
  return (
    <div className="flex flex-col gap-2">
      <SectionLabel as="h3">Accounts</SectionLabel>
      <AccountSwitch machine={machine} onSwitched={onSwitched} rows />
    </div>
  )
}

function Stat({ label, children }: { label: string; children: React.ReactNode }) {
  return (
    <div className="flex min-w-0 flex-col gap-0.5">
      <dt className="text-caption text-muted-foreground">{label}</dt>
      <dd className="min-w-0 break-words">{children}</dd>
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

  return (
    <PanelCard as="li" tone={machine.online ? undefined : 'warn'} className="flex flex-col gap-4">
      <div className="flex flex-wrap items-center gap-x-3 gap-y-2">
        <span aria-hidden="true"
          className="flex size-10 shrink-0 items-center justify-center rounded-lg bg-well text-muted-foreground">
          <Monitor strokeWidth={1.75} className="size-5" />
        </span>
        {renaming ? (
          <form className="flex flex-wrap items-center gap-2" onSubmit={(e) => {
            e.preventDefault()
            if (!name.trim()) return
            void run(async () => { await renameMachine(machine.id, name.trim()); setRenaming(false) })
          }}>
            <Input aria-label="Machine name" className="machine w-48 max-w-full" value={name} autoComplete="off"
              autoCapitalize="off" spellCheck={false} onChange={(e) => setName(e.target.value)} />
            <Button type="submit" size="sm" disabled={!name.trim()}>Save</Button>
            <Button type="button" variant="ghost" size="sm"
              onClick={() => { setRenaming(false); setName(machine.name) }}>Cancel</Button>
          </form>
        ) : (
          <h2 className="min-w-0 break-words text-lead font-semibold" translate="no">{machine.name}</h2>
        )}
        {machine.online
          ? <StateChip label="online" tone="good" icon={Wifi} />
          : <StateChip label="offline" tone="warn" icon={WifiOff} />}
        <span className="ml-auto text-caption text-muted-foreground">
          heartbeat <Age iso={machine.last_seen_at} seconds />
        </span>
      </div>

      <Well>
        <dl className="grid grid-cols-3 gap-2">
          <Stat label="Sessions">
            <span className="num text-title">{machine.non_ended_sessions}</span>
          </Stat>
          <Stat label="Agent"><span className="num text-body">{machine.agent_version ?? '-'}</span></Stat>
          <Stat label="cswap">
            <span className="num block text-body">{machine.cswap_version ?? '-'}</span>
            {machine.cswap_auto !== null && (
              <span className={cn('block text-caption', machine.cswap_auto ? toneText.good : 'text-muted-foreground')}>
                {machine.cswap_auto ? 'running' : 'not running'}
              </span>
            )}
          </Stat>
        </dl>
      </Well>

      {/* History is its own tab and mounts only when opened: each look makes
          the Mac read its newest transcripts. */}
      <Tabs defaultValue="details">
        <TabsList>
          <TabsTrigger value="details">Details</TabsTrigger>
          <TabsTrigger value="history">History</TabsTrigger>
        </TabsList>
        <TabsContent value="details" className="flex flex-col gap-4">
          <div className="flex flex-col gap-1.5">
            <p className="text-meta font-medium text-muted-foreground">Roots</p>
            {machine.roots && machine.roots.length > 0 ? (
              <ul className="flex flex-wrap gap-1.5">
                {machine.roots.map((root) => (
                  <li key={root} translate="no"
                    className="machine break-all rounded-sm bg-well px-2 py-0.5 text-meta">{root}</li>
                ))}
              </ul>
            ) : <span className="text-subtle">-</span>}
          </div>

          <Accounts machine={machine} onSwitched={refresh} />
          {machine.has_watchdog && <WatchdogSection machine={machine} />}
        </TabsContent>
        <TabsContent value="history">
          <HistoryTab machineId={machine.id} />
        </TabsContent>
      </Tabs>

      <div className="flex flex-wrap gap-2 border-t border-border pt-3">
        <Button variant="ghost" size="sm" onClick={() => { setName(machine.name); setRenaming(true) }}>
          Rename
        </Button>
        <Button variant="ghost" size="sm" className={toneText.bad} onClick={() => setRemoving(true)}>
          Remove
        </Button>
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
      <div className="flex flex-col gap-6">
        {/* With no machines the empty state carries the one Add machine button. */}
        <PageHeader
          title="Machines"
          actions={data && data.length === 0 ? undefined : <AddMachine onAdded={refresh} />}
        />
        {error && <Banner kind={data ? 'stale' : kind} />}
        {!error && stale && data && <Banner kind="stale" />}
        {!data && !error && <Loading what="Loading machines" level="rows" count={2} />}
        {data && data.length === 0 && (
          <EmptyState icon={Server} action={<AddMachine onAdded={refresh} />}>
            No machines yet. Add one to pair it.
          </EmptyState>
        )}
        {data && data.length > 0 && (
          <ul className="grid grid-cols-1 items-start gap-4 md:grid-cols-2">
            {data.map((machine) => <MachineCard key={machine.id} machine={machine} refresh={refresh} />)}
          </ul>
        )}
      </div>
    </PageShell>
  )
}
