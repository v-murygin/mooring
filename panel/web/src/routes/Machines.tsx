// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/app/(app)/machine/[id].tsx (MIT)

import { ChevronDown, Monitor, Moon, Server, WifiOff } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import { useNavigate, useSearchParams } from 'react-router-dom'

import { ApiError } from '@/api/client'
import { listMachines, reachable, reachWord, removeMachine, type Machine } from '@/api/machines'
import { AccountSwitch } from '@/components/AccountSwitch'
import { AddMachine } from '@/components/AddMachine'
import { Age } from '@/components/Age'
import { Banner } from '@/components/Banner'
import { Confirm } from '@/components/Confirm'
import { EmptyState } from '@/components/EmptyState'
import { HistoryTab } from '@/components/HistoryTab'
import { Item, ItemGroup } from '@/components/ItemGroup'
import { JoinRequests } from '@/components/JoinRequests'
import { Lamp } from '@/components/Lamp'
import { Loading } from '@/components/Loading'
import { MachineName } from '@/components/MachineName'
import { Notice } from '@/components/Notice'
import { OfflineHelp } from '@/components/OfflineHelp'
import { AppBar, PageHeader, PageShell } from '@/components/PageShell'
import { WatchdogSection } from '@/components/WatchdogSection'
import { CLAUDE, agentEntry, agentLabel, agentsOf, isOff } from '@/lib/agents'
import { toneText } from '@/lib/tone'
import { cn } from '@/lib/utils'
import { usePoll } from '@/usePoll'

const detailHref = (id: number) => `/machines?machine=${id}`

type Reach = 'online' | 'asleep' | 'offline'

/** The Monitor tile with the reach dot on its corner: 28px in a list row,
 *  56px at the top of the detail. The dot is decoration; the word "online",
 *  "asleep" or "offline" beside it carries the state. */
function MachineTile({ reach, large = false }: { reach: Reach; large?: boolean }) {
  return (
    <span aria-hidden="true" className={cn(
      'relative flex shrink-0 items-center justify-center text-foreground',
      large && 'size-14 rounded-[28%] bg-card',
    )}>
      <Monitor strokeWidth={1.75} className={large ? 'size-7' : 'size-4'} />
      <span className={cn(
        'absolute flex rounded-full ring-2',
        large ? '-bottom-0.5 -right-0.5 ring-background' : '-bottom-1 -right-1.5 ring-well',
      )}>
        <Lamp tone={reach === 'online' ? 'good' : reach === 'asleep' ? 'idle' : 'warn'}
          hollow={reach !== 'online'} size="md" />
      </span>
    </span>
  )
}

/** "online" in the good tone, "asleep" muted with its moon, or "offline" in
 *  warn with its glyph: warn is never colour alone. */
function OnlineWord({ reach }: { reach: Reach }) {
  if (reach === 'asleep') {
    return (
      <span className="inline-flex items-center gap-1 text-muted-foreground">
        <Moon aria-hidden="true" strokeWidth={1.75} className="size-3.5" />
        asleep
      </span>
    )
  }
  return reach === 'online' ? (
    <span className={toneText.good}>online</span>
  ) : (
    <span className={cn('inline-flex items-center gap-1', toneText.warn)}>
      <WifiOff aria-hidden="true" strokeWidth={1.75} className="size-3.5" />
      offline
    </span>
  )
}

function MachineRow({ machine }: { machine: Machine }) {
  return (
    <Item
      to={detailHref(machine.id)}
      chevron
      icon={<MachineTile reach={reachWord(machine)} />}
      title={<span translate="no">{machine.name}</span>}
      subtitle={reachable(machine) ? (
        <>
          <OnlineWord reach="online" /> · {machine.non_ended_sessions} running · heartbeat{' '}
          <Age iso={machine.last_seen_at} seconds />
        </>
      ) : (
        <>
          <OnlineWord reach={reachWord(machine)} /> · last seen <Age iso={machine.last_seen_at} />
        </>
      )}
    />
  )
}

/** The machine's facts and the one thing done to the machine itself. Remove asks
 *  first, with the sentence that says what it costs, and goes back to the list
 *  once core has done it. */
function Details({ machine, refresh }: { machine: Machine; refresh: () => void }) {
  const navigate = useNavigate()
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
    <div className="flex flex-col gap-2">
      <ItemGroup title="Details">
        <Item title="Agent version" detail={<span translate="no">{machine.agent_version ?? '-'}</span>} />
        <Item title="cswap" detail={<span translate="no">{machine.cswap_version ?? '-'}</span>} />
        <Item
          title="Roots"
          subtitle={machine.roots && machine.roots.length > 0 ? (
            <span className="flex flex-wrap gap-1.5 pt-1">
              {machine.roots.map((root) => (
                <span key={root} translate="no"
                  className="machine break-all rounded-sm bg-well px-1.5 py-0.5 text-foreground">{root}</span>
              ))}
            </span>
          ) : '-'}
        />
        <Item title="Heartbeat" right={<span className="text-meta"><Age iso={machine.last_seen_at} seconds /></span>} />
        <Item title="Remove" destructive onClick={() => setRemoving(true)} />
      </ItemGroup>
      {failed && <Notice>{failed}</Notice>}
      {removing && (
        <Confirm
          title={`Remove ${machine.name}?`}
          detail="Removes this machine's token. Its sessions stay in the list."
          confirmLabel="Remove machine"
          destructive
          onConfirm={() => {
            setRemoving(false)
            void run(async () => {
              await removeMachine(machine.id)
              navigate('/machines', { replace: true })
            })
          }}
          onCancel={() => setRemoving(false)}
        />
      )}
    </div>
  )
}

/** Past conversations, asked for only when the owner opens them: each look
 *  makes the Mac read its newest transcripts. Opening is one way - the rows
 *  stay mounted, so a second look is not a second scan. Focus moves to the
 *  group, because the button that was pressed is gone. */
function PastConversations({ machineId, offAgents }: { machineId: number; offAgents: string[] }) {
  const [open, setOpen] = useState(false)
  const group = useRef<HTMLDivElement>(null)
  useEffect(() => { if (open) group.current?.focus() }, [open])
  return (
    <div ref={group} tabIndex={-1} className="outline-none">
      <ItemGroup title="Past conversations">
        {open ? (
          <HistoryTab machineId={machineId} offAgents={offAgents} />
        ) : (
          <Item title="Show past conversations" onClick={() => setOpen(true)}
            right={<ChevronDown aria-hidden="true" strokeWidth={1.75} className="size-4 text-muted-foreground" />} />
        )}
      </ItemGroup>
    </div>
  )
}

/** One machine, Happy's machine screen: the status at the top, then grouped
 *  lists - Agents, each agent's accounts, Sessions, Shell, Past conversations, Watchdog,
 *  Details. Claude's accounts carry cswap's version and whether its automatic switch runs. */
function MachineDetail({ machine, refresh }: { machine: Machine; refresh: () => void }) {
  const autoSwitch = agentEntry(machine, CLAUDE)?.auto_switch
  const cswap = [
    machine.cswap_version && `cswap ${machine.cswap_version}`,
    autoSwitch && (autoSwitch.running ? 'auto running' : 'auto not running'),
  ].filter(Boolean).join(' · ')
  const agents = agentsOf(machine)
  const withAccounts = [...new Set((machine.accounts ?? []).map((a) => a.agent))]
  return (
    <>
      <div className="flex items-center gap-4 px-4">
        <MachineTile reach={reachWord(machine)} large />
        <div className="flex min-w-0 flex-col gap-0.5">
          <p className="text-lead"><OnlineWord reach={reachWord(machine)} /></p>
          <p className="text-meta text-muted-foreground">
            {machine.online ? 'heartbeat ' : 'last seen '}
            <Age iso={machine.last_seen_at} seconds={machine.online} />
          </p>
        </div>
      </div>

      <MachineName machine={machine} onRenamed={refresh} />

      {!reachable(machine) && <OfflineHelp machine={machine} variant="inline" />}

      <ItemGroup title="Agents">
        {agents.length > 0 ? agents.map((a) => (
          <Item key={a.agent} title={agentLabel(a.agent, a)}
            detail={[a.version, isOff(a) && 'off', a.signed_in === false && 'signed out']
              .filter(Boolean).join(' · ') || undefined} />
        )) : (
          <li className="px-4 py-3 text-body text-muted-foreground">No agent report yet</li>
        )}
      </ItemGroup>

      {withAccounts.length > 0 ? withAccounts.map((agent) => (
        <AccountSwitch key={agent} machine={machine} agent={agent} onSwitched={refresh} rows
          title={`${agentLabel(agent)} accounts`}
          footer={agent === CLAUDE && cswap ? cswap : undefined} />
      )) : (
        <ItemGroup title="Accounts" footer={cswap || undefined}>
          <li className="px-4 py-3 text-body text-muted-foreground">No account report yet</li>
        </ItemGroup>
      )}

      <ItemGroup title="Sessions">
        <Item title="Running sessions" detail={String(machine.non_ended_sessions)} />
      </ItemGroup>

      {reachable(machine) && (
        <ItemGroup title="Shell">
          <Item title="Open shell" to={`/machines/${machine.id}/shell`} chevron />
        </ItemGroup>
      )}

      <PastConversations machineId={machine.id}
        offAgents={(machine.agents ?? []).filter(isOff).map((a) => a.agent)} />

      {machine.has_watchdog && <WatchdogSection machine={machine} />}

      <Details machine={machine} refresh={refresh} />
    </>
  )
}

/** `/machines` is the list; `/machines?machine=<id>` is one machine's screen
 *  (a query parameter, so the server's route enumeration is unchanged). One
 *  poll feeds both. An id that is not in the list - a removed machine, a stale
 *  link - shows the list with a notice rather than an empty screen. */
export function Machines() {
  const { data, error, stale, refresh } = usePoll(listMachines)
  const [params] = useSearchParams()
  const wanted = params.get('machine')
  const kind = error instanceof ApiError && error.status === 503 ? 'misconfigured' : 'unreachable'
  const machine = wanted !== null ? data?.find((m) => String(m.id) === wanted) : undefined

  // A query change is not a route change, so App's focus-on-navigation does
  // not run: moving between the list and a machine puts focus on `main` here,
  // or it is left on a link that no longer exists.
  const shown = useRef(wanted)
  useEffect(() => {
    if (shown.current === wanted) return
    shown.current = wanted
    document.getElementById('main')?.focus()
  }, [wanted])

  const banners = (
    <>
      {error && <Banner kind={data ? 'stale' : kind} />}
      {!error && stale && data && <Banner kind="stale" />}
    </>
  )

  if (machine) {
    return (
      <>
        <AppBar back={{ to: '/machines', label: 'Machines' }} title={machine.name} />
        <PageShell underBar>
          <div className="flex flex-col gap-6">
            {banners}
            <MachineDetail key={machine.id} machine={machine} refresh={refresh} />
          </div>
        </PageShell>
      </>
    )
  }

  return (
    <PageShell>
      <div className="flex flex-col gap-6">
        {/* With no machines the empty state carries the one Add machine button. */}
        <PageHeader
          title="Machines"
          actions={data && data.length === 0 ? undefined : <AddMachine onAdded={refresh} compact />}
        />
        {banners}
        <JoinRequests onChanged={refresh} />
        {wanted !== null && data && (
          <Notice tone="warn">{`No machine ${wanted} in the list. It may have been removed.`}</Notice>
        )}
        {!data && !error && <Loading what="Loading machines" level="rows" count={2} />}
        {data && data.length === 0 && (
          <EmptyState icon={Server} action={<AddMachine onAdded={refresh} />}>
            No machines yet. Add one to pair it.
          </EmptyState>
        )}
        {data && data.length > 0 && (
          <ItemGroup>
            {data.map((m) => <MachineRow key={m.id} machine={m} />)}
          </ItemGroup>
        )}
      </div>
    </PageShell>
  )
}
