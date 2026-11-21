import { useId, useState } from 'react'

import { commandOutcomeText, waitForCommand } from '@/api/sessions'
import { switchAccount, type Account, type Machine } from '@/api/machines'
import { Confirm } from '@/components/Confirm'
import { Field } from '@/components/Field'
import { StateChip } from '@/components/StateChip'
import { UsageMeter } from '@/components/UsageMeter'
import { Button } from '@/components/ui/button'
import {
  Select, SelectContent, SelectItem, SelectTrigger, SelectValue,
} from '@/components/ui/select'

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

/** The account choice for a new or resumed session: the active account first
 *  as "Keep #N", the warning under the select when another one is picked. */
export function AccountSelect({
  machine, value, onChange,
}: {
  machine: SwitchMachine
  value: number | null
  onChange: (account: number) => void
}) {
  const id = useId()
  const accounts = machine.accounts
  if (!accounts || accounts.active === null) return null
  const { active } = accounts
  const others = accounts.accounts.filter((a) => a.number !== active)
  const chosen = value ?? active
  return (
    <Field label="Account" htmlFor={id}>
      <Select value={String(chosen)} onValueChange={(v) => onChange(Number(v))}>
        <SelectTrigger id={id} aria-label="Account" className="w-fit max-w-full self-start rounded-full">
          <SelectValue />
        </SelectTrigger>
        <SelectContent>
          <SelectItem value={String(active)}>Keep #{active}</SelectItem>
          {others.map((a) => (
            <SelectItem key={a.number} value={String(a.number)}>{label(a)}</SelectItem>
          ))}
        </SelectContent>
      </Select>
      {chosen !== active && (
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
 *  By default it is just the buttons. With `rows` it draws every account as a
 *  row (number, name, `active` chip, the two usage meters) and puts a small
 *  "Switch" on each non-active one - same Confirm flow, and the button's
 *  accessible name stays "Switch to #n - name". */
export function AccountSwitch({
  machine, onSwitched, rows = false,
}: {
  machine: SwitchMachine
  onSwitched?: () => void
  rows?: boolean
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
        <ul className="flex flex-col divide-y divide-border rounded-md border border-border">
          {accounts.accounts.map((a) => (
            <li key={a.number} className="flex flex-col gap-2 p-3">
              <div className="flex flex-wrap items-center gap-x-2 gap-y-1">
                <span className="machine text-meta text-muted-foreground">#{a.number}</span>
                <span className="min-w-0 break-words text-body font-medium">{a.alias ?? a.email ?? '-'}</span>
                {a.alias && a.email && (
                  <span className="machine min-w-0 break-all text-meta text-muted-foreground">{a.email}</span>
                )}
                <span className="ml-auto flex items-center">
                  {a.number === accounts.active ? (
                    <StateChip label="active" tone="idle" />
                  ) : (
                    <Button variant="outline" size="sm" disabled={busy} aria-label={`Switch to ${label(a)}`}
                      onClick={() => setTarget(a.number)}>
                      Switch
                    </Button>
                  )}
                </span>
              </div>
              <div className="grid grid-cols-1 gap-x-6 gap-y-1.5 sm:grid-cols-2">
                <UsageMeter label="5 h" pct={pct(a.usage, 'fiveHour')} />
                <UsageMeter label="7 d" pct={pct(a.usage, 'sevenDay')} />
              </div>
            </li>
          ))}
        </ul>
      ) : (
        <div className="flex flex-wrap gap-2">
          {accounts.accounts.filter((a) => a.number !== accounts.active).map((a) => (
            <Button key={a.number} variant="outline" disabled={busy} onClick={() => setTarget(a.number)}>
              Switch to {label(a)}
            </Button>
          ))}
        </div>
      )}
      {busy && <p className="text-meta text-muted-foreground">Switching...</p>}
      {outcome && <p role="alert" className="text-meta">{outcome}</p>}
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
