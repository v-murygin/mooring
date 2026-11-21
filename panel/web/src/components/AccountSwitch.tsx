import { useState } from 'react'

import { commandOutcomeText, waitForCommand } from '@/api/sessions'
import { switchAccount, type Machine } from '@/api/machines'
import { Confirm } from '@/components/Confirm'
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

/** The account choice for a new or resumed session: the active account first
 *  as "Keep #N", the warning under the select when another one is picked. */
export function AccountSelect({
  machine, value, onChange,
}: {
  machine: SwitchMachine
  value: number | null
  onChange: (account: number) => void
}) {
  const accounts = machine.accounts
  if (!accounts || accounts.active === null) return null
  const { active } = accounts
  const others = accounts.accounts.filter((a) => a.number !== active)
  const chosen = value ?? active
  return (
    <div className="space-y-2">
      <Select value={String(chosen)} onValueChange={(v) => onChange(Number(v))}>
        <SelectTrigger aria-label="Account"><SelectValue /></SelectTrigger>
        <SelectContent>
          <SelectItem value={String(active)}>Keep #{active}</SelectItem>
          {others.map((a) => (
            <SelectItem key={a.number} value={String(a.number)}>{label(a)}</SelectItem>
          ))}
        </SelectContent>
      </Select>
      {chosen !== active && (
        <p className="text-sm text-muted-foreground">
          {switchWarning(machine.name, chosen, machine.non_ended_sessions)}
        </p>
      )}
    </div>
  )
}

/** One button per non-active account; confirming sends one switch and waits for
 *  the machine to answer, so an expired or failed switch is said, not hidden. */
export function AccountSwitch({
  machine, onSwitched,
}: {
  machine: SwitchMachine
  onSwitched?: () => void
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
    <div className="space-y-2">
      <div className="flex flex-wrap gap-2">
        {accounts.accounts.filter((a) => a.number !== accounts.active).map((a) => (
          <Button key={a.number} variant="outline" disabled={busy} onClick={() => setTarget(a.number)}>
            Switch to {label(a)}
          </Button>
        ))}
      </div>
      {busy && <p className="text-sm text-muted-foreground">Switching...</p>}
      {outcome && <p role="alert" className="text-sm">{outcome}</p>}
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
