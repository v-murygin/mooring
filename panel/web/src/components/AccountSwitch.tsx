import { Check } from 'lucide-react'
import { useId, useState, type ReactNode } from 'react'

import { commandOutcomeText, waitForCommand } from '@/api/sessions'
import { switchAccount, type Account, type Machine } from '@/api/machines'
import { Confirm } from '@/components/Confirm'
import { Field } from '@/components/Field'
import { ItemGroup } from '@/components/ItemGroup'
import { UsageMeter } from '@/components/UsageMeter'
import { Button } from '@/components/ui/button'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select'
import { cn } from '@/lib/utils'

type SwitchMachine = Pick<Machine, 'id' | 'name' | 'accounts' | 'non_ended_sessions'>

/** A cswap switch moves every running session on the machine in place, the
 *  ones the owner started in a terminal included - so the line says so. */
export function switchWarning(machineName: string, account: number, otherSessions: number): string {
  if (otherSessions === 0) return `Switching ${machineName} to #${account}.`
  return `Switching ${machineName} to #${account} also switches its ${otherSessions} other running sessions, including ones you started yourself.`
}

function label(a: { number: number; alias: string | null; email: string | null }): string {
  const name = a.alias || a.email
  return name ? `#${a.number} - ${name}` : `#${a.number}`
}

/** `usage` is cswap's `{fiveHour: {pct}, sevenDay: {pct, ...}}`, or null. */
function pct(usage: Account['usage'], window: 'fiveHour' | 'sevenDay'): number | null {
  const value = (usage?.[window] as { pct?: unknown } | undefined)?.pct
  return typeof value === 'number' ? value : null
}

const KEEP = 'keep'

/** The account choice for a new or resumed session: the active account first
 *  as "Keep #N", the warning under the select when another one is picked.
 *
 *  With `onKeep` (a schedule, which runs later on whatever account the Mac is
 *  on then) the first item is "Keep the current account" (`value` null), and
 *  every account, the active one too, is an explicit switch. */
export function AccountSelect({
  machine, value, onChange, onKeep,
}: {
  machine: SwitchMachine
  value: number | null
  onChange: (account: number) => void
  onKeep?: () => void
}) {
  const id = useId()
  const accounts = machine.accounts
  if (!accounts || accounts.active === null) return null
  const { active } = accounts
  const keep = onKeep !== undefined
  const listed = keep ? accounts.accounts : accounts.accounts.filter((a) => a.number !== active)
  const chosen = value ?? (keep ? null : active)
  return (
    <Field label="Account" htmlFor={id}>
      <Select value={chosen === null ? KEEP : String(chosen)}
        onValueChange={(v) => (v === KEEP ? onKeep?.() : onChange(Number(v)))}>
        <SelectTrigger id={id} aria-label="Account" className="w-fit max-w-full self-start rounded-full">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          {keep
            ? <SelectItem value={KEEP}>Keep the current account</SelectItem>
            : <SelectItem value={String(active)}>Keep #{active}</SelectItem>}
          {listed.map((a) => (
            <SelectItem key={a.number} value={String(a.number)}>
              {keep && a.number === active ? `${label(a)} - active now` : label(a)}
            </SelectItem>
          ))}
        </SelectContent>
      </Select>
      {chosen !== null && chosen !== active && (
        <p className="text-meta text-muted-foreground">
          {switchWarning(machine.name, chosen, machine.non_ended_sessions)}
        </p>
      )}
    </Field>
  )
}

/** One button per non-active account; confirming sends one switch and waits for
 *  the machine to answer, so an expired or failed switch is said, not hidden.
 *
 *  By default it is just the buttons. With `rows` it is the machine screen's
 *  "Accounts" group (an `ItemGroup`, `footer` under it): every account a row
 *  (number, name, the `active` word, the two usage meters under them) with a
 *  small "Switch" on each non-active one and a check on the active one - same
 *  Confirm flow, and the button's accessible name stays "Switch to #n - name".
 *  `title` is the group's title, "Accounts" unless the screen names it at its
 *  own heading level (Session info's "Account"). */
export function AccountSwitch({
  machine, onSwitched, rows = false, footer, title = 'Accounts',
}: {
  machine: SwitchMachine
  onSwitched?: () => void
  rows?: boolean
  footer?: ReactNode
  title?: ReactNode
}) {
  const [target, setTarget] = useState<number | null>(null)
  const [busy, setBusy] = useState(false)
  const [outcome, setOutcome] = useState<string | null>(null)
  const accounts = machine.accounts
  if (!accounts) return null

  async function confirm(account: number) {
    setTarget(null)
    setBusy(true)
    setOutcome(null)
    try {
      const { command_id } = await switchAccount(machine.id, account)
      const status = await waitForCommand(command_id)
      const text = commandOutcomeText(machine.name, status)
      if (text) setOutcome(text)
      else if (status.status === 'done') onSwitched?.()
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
          {accounts.accounts.map((a) => (
            // A row of the group drawn by hand: an Item has no place for the
            // meters. The divider is Item's own (hidden on the first row).
            <li key={a.number} className="group/item relative flex flex-col gap-2 px-4 py-3">
              <span aria-hidden="true"
                className="pointer-events-none absolute left-4 right-0 top-0 h-px bg-border group-first/item:hidden" />
              <div className="flex min-h-8 items-center gap-3 coarse:min-h-11">
                <div className="flex min-w-0 flex-1 flex-wrap items-baseline gap-x-2">
                  <span className="machine text-meta text-muted-foreground">#{a.number}</span>
                  <span translate="no" className="min-w-0 break-words text-body font-medium">
                    {a.alias ?? a.email ?? '-'}
                  </span>
                  {a.alias && a.email && (
                    <span translate="no" className="machine min-w-0 break-all text-meta text-muted-foreground">
                      {a.email}
                    </span>
                  )}
                  {a.number === accounts.active && (
                    <span className="text-meta text-muted-foreground">active</span>
                  )}
                </div>
                {a.number === accounts.active ? (
                  <Check aria-hidden="true" strokeWidth={2} className="size-4 shrink-0 text-foreground" />
                ) : (
                  <Button variant="quiet" size="sm" className="shrink-0" disabled={busy}
                    aria-label={`Switch to ${label(a)}`} onClick={() => setTarget(a.number)}>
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
      ) : (
        <div className="flex flex-wrap gap-2">
          {accounts.accounts.filter((a) => a.number !== accounts.active).map((a) => (
            <Button key={a.number} variant="outline" disabled={busy} onClick={() => setTarget(a.number)}>
              Switch to {label(a)}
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
