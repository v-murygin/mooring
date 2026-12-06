import { Check } from 'lucide-react'
import { useId, useState, type ReactNode } from 'react'

import { commandOutcomeText, waitForCommand } from '@/api/sessions'
import { accountLabel, switchAccount, type Account, type Machine } from '@/api/machines'
import { Confirm } from '@/components/Confirm'
import { Field } from '@/components/Field'
import { ItemGroup } from '@/components/ItemGroup'
import { UsageMeter } from '@/components/UsageMeter'
import { Button } from '@/components/ui/button'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select'
import { accountsOf, activeAccount, hasAccountChoice, switchesAccounts } from '@/lib/agents'
import { cn } from '@/lib/utils'

type SwitchMachine = Pick<Machine, 'id' | 'name' | 'accounts' | 'non_ended_sessions'>

/** A cswap switch moves every running session on the machine in place, the
 *  ones the owner started in a terminal included - so the line says so. */
export function switchWarning(machineName: string, account: number, otherSessions: number): string {
  if (otherSessions === 0) return `Switching ${machineName} to #${account}.`
  return `Switching ${machineName} to #${account} also switches its ${otherSessions} other running sessions, including ones you started yourself.`
}

const label = accountLabel

/** `usage` is `{fiveHour: {pct}, sevenDay: {pct, ...}}`, or null. */
function pct(usage: Account['usage'], window: 'fiveHour' | 'sevenDay'): number | null {
  const value = (usage?.[window] as { pct?: unknown } | undefined)?.pct
  return typeof value === 'number' ? value : null
}

const ACTIVE = 'active'

/** What a pinned session is told, under the choice. */
const pinNote = (account: number) =>
  `A pinned session stays on #${account} and does not follow a switch of the Mac's account.`

/** The account choice for a new or resumed session of `agent`, or a schedule: `value` null
 *  runs it on that agent's active account on the Mac, which it follows when the Mac switches;
 *  a number pins it to that account (the active one too), and the line under the choice says
 *  a pinned session does not follow a switch. A signed-out account is listed but cannot be
 *  chosen. Nothing here switches the Mac. Nothing is shown while the agent has no active
 *  account. */
export function AccountSelect({
  machine, agent, value, onChange,
}: {
  machine: SwitchMachine
  agent: string
  value: number | null
  onChange: (account: number | null) => void
}) {
  const id = useId()
  const active = activeAccount(machine, agent)
  const accounts = accountsOf(machine, agent)
  // A pin to an account the Mac no longer lists stays visible, so it can be cleared.
  const stale = value !== null && !accounts.some((a) => a.id === value)
  if (!active && !stale) return null
  return (
    <Field label="Account" htmlFor={id}>
      <Select value={value === null ? ACTIVE : String(value)}
        onValueChange={(v) => onChange(v === ACTIVE ? null : Number(v))}>
        <SelectTrigger id={id} aria-label="Account" className="w-fit max-w-full self-start rounded-full">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={ACTIVE}>The Mac's active account{active && ` (#${active.id})`}</SelectItem>
          {stale && <SelectItem value={String(value)} disabled>#{value} (no longer on this Mac)</SelectItem>}
          {accounts.map((a) => (
            <SelectItem key={a.id} value={String(a.id)} disabled={!a.signed_in}>
              Pin to {label(a)}{!a.signed_in && ' (signed out)'}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {value !== null && <p className="text-meta text-muted-foreground">{pinNote(value)}</p>}
    </Field>
  )
}

/** One agent's accounts on the Mac. Only Claude's switch (the Mac's switch is cswap's): one
 *  button per non-active account, and a confirmed switch waits for the machine, so an expired
 *  or failed one is said, and `onSwitched` gets the account. With `rows` it is an `ItemGroup`
 *  (a row per account with its meters, and "signed out" for one that is); the button's name
 *  stays "<verb> #n - name" ("Switch to" by default). `only` limits the rows to one account:
 *  the information line of a session whose agent has no Mac switch to offer, which has no
 *  Switch either, however many accounts the agent has. */
export function AccountSwitch({
  machine, agent, onSwitched, rows = false, footer, title = 'Accounts', verb = 'Switch to', only,
}: {
  machine: SwitchMachine
  agent: string
  onSwitched?: (account: number) => void
  rows?: boolean
  footer?: ReactNode
  title?: ReactNode
  verb?: string
  only?: number
}) {
  const [target, setTarget] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const [outcome, setOutcome] = useState<string | null>(null)
  const all = accountsOf(machine, agent)
  const accounts = only === undefined ? all : all.filter((a) => a.id === only)
  const switches = switchesAccounts(agent) && hasAccountChoice(machine, agent) && only === undefined
  if (accounts.length === 0) return null

  async function confirm(account: number) {
    setTarget(null)
    setBusy(true)
    setOutcome(null)
    try {
      const { command_id } = await switchAccount(machine.id, account)
      const status = await waitForCommand(command_id)
      const text = commandOutcomeText(machine.name, status)
      if (text) setOutcome(text)
      else if (status.status === 'done') onSwitched?.(account)
      else setOutcome(`${machine.name} has not confirmed the switch yet`)
    } catch (err) {
      setOutcome(`Failed: ${err instanceof Error ? err.message : 'unknown error'}`)
    } finally {
      setBusy(false)
    }
  }

  return (
    <div className="flex flex-col gap-2">
      {rows ? (
        <ItemGroup title={title} footer={footer}>
          {accounts.map((a) => (
            // A row of the group drawn by hand: an Item has no place for the
            // meters. The divider is Item's own (hidden on the first row).
            <li key={a.id} className="group/item relative flex flex-col gap-2 px-4 py-3">
              <span aria-hidden="true"
                className="pointer-events-none absolute left-4 right-0 top-0 h-px bg-border group-first/item:hidden" />
              <div className="flex min-h-8 items-center gap-3 coarse:min-h-11">
                <div className="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-2">
                  <span className="machine text-meta text-muted-foreground">#{a.id}</span>
                  <span translate="no" className="min-w-0 break-words text-body font-medium">
                    {a.label || '-'}
                  </span>
                  {a.active && <span className="text-meta text-muted-foreground">active</span>}
                  {!a.signed_in && <span className="text-meta text-muted-foreground">signed out</span>}
                </div>
                {a.active ? (
                  <Check aria-hidden="true" strokeWidth={2} className="size-4 shrink-0 text-foreground" />
                ) : switches && (
                  <Button variant="quiet" size="sm" className="shrink-0" disabled={busy}
                    aria-label={`${verb} ${label(a)}`} onClick={() => setTarget(a.id)}>
                    Switch
                  </Button>
                )}
              </div>
              <div className="grid max-w-md grid-cols-2 gap-x-6">
                <UsageMeter label="5 h" pct={pct(a.usage, 'fiveHour')} />
                <UsageMeter label="7 d" pct={pct(a.usage, 'sevenDay')} />
              </div>
            </li>
          ))}
        </ItemGroup>
      ) : switches && (
        <div className="flex flex-wrap gap-2">
          {accounts.filter((a) => !a.active && a.signed_in).map((a) => (
            <Button key={a.id} variant="outline" disabled={busy} onClick={() => setTarget(a.id)}>
              {verb} {label(a)}
            </Button>
          ))}
        </div>
      )}
      {busy && <p className={cn('text-meta text-muted-foreground', rows && 'px-4')}>Switching...</p>}
      {outcome && <p role="alert" className={cn('text-meta', rows && 'px-4')}>{outcome}</p>}
      {target !== null && (
        <Confirm
          title={`Switch ${machine.name} to #${target}?`}
          detail={switchWarning(machine.name, target, machine.non_ended_sessions)}
          confirmLabel="Switch"
          onConfirm={() => confirm(target)}
          onCancel={() => setTarget(null)}
        />
      )}
    </div>
  )
}
