import { Play, RotateCw, Square } from 'lucide-react'
import { useState } from 'react'

import { watchdogCommand, watchdogStatus, type Machine, type WatchdogCommand } from '@/api/machines'
import { Age } from '@/components/Age'
import { Confirm } from '@/components/Confirm'
import { Field } from '@/components/Field'
import { Item, ItemGroup } from '@/components/ItemGroup'
import { Lamp } from '@/components/Lamp'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { usePoll } from '@/usePoll'

/** What core's `watchdog.status` returns (the client types it `unknown`). */
interface WatchdogStatus {
  heartbeat: { at: string; age_seconds: number; version: string; pid: number } | null
  commands: { id: number; command: string; status: string; requested_at: string; detail: string | null }[]
}

// core's TAG_RE: update takes a release tag, never a branch name.
const TAG = /^v[0-9]+\.[0-9]+\.[0-9]+$/

const CONFIRMED: Exclude<WatchdogCommand, 'update'>[] = ['start', 'stop', 'restart']
const noun: Record<string, string> = { start: 'Start', stop: 'Stop', restart: 'Restart' }
const ICON = { start: Play, stop: Square, restart: RotateCw }

/** The watchdog on one machine, as the machine screen's "Watchdog" group: its
 *  beat, its version and its last command as rows, Start / Stop / Restart as
 *  rows that open the Confirm, and the Update row with its tag field. Rendered
 *  only for a machine whose `has_watchdog` is true. */
export function WatchdogSection({ machine }: { machine: Pick<Machine, 'id' | 'name'> }) {
  const { data, error, refresh } = usePoll(
    () => watchdogStatus(machine.id) as Promise<WatchdogStatus>, [machine.id])
  const [confirming, setConfirming] = useState<Exclude<WatchdogCommand, 'update'> | null>(null)
  const [tag, setTag] = useState('')
  const [busy, setBusy] = useState(false)
  const [outcome, setOutcome] = useState<string | null>(null)
  const [failed, setFailed] = useState<string | null>(null)

  async function send(command: WatchdogCommand, withTag?: string) {
    setConfirming(null)
    setBusy(true)
    setOutcome(null)
    setFailed(null)
    try {
      await watchdogCommand(machine.id, command, withTag)
      setOutcome(`${noun[command] ?? 'Update'} requested`)
      refresh()
    } catch (err) {
      setFailed(err instanceof Error ? err.message : 'The request failed')
    } finally {
      setBusy(false)
    }
  }

  const beat = data?.heartbeat ?? null
  const last = data?.commands[0] ?? null
  const tagOk = TAG.test(tag.trim())
  // Same threshold as the Age beside it: two minutes without a beat is stale.
  const stale = beat !== null && Date.now() - Date.parse(beat.at) >= 2 * 60000
  return (
    <div className="flex flex-col gap-2">
      <ItemGroup title="Watchdog">
        {error && !data && <li className="px-4 py-3"><Notice>{error.message}</Notice></li>}
        {!error && !data && <li className="px-4 py-3"><Loading what="Reading the watchdog" level="block" /></li>}
        {data && (
          <>
            <Item
              title="Status"
              right={(
                <span className="flex items-center gap-2 text-meta text-muted-foreground">
                  <Lamp tone={beat ? (stale ? 'warn' : 'good') : 'idle'} hollow={!beat} />
                  {beat ? <span>last beat <Age iso={beat.at} warnAfterMin={2} seconds /></span> : 'never'}
                </span>
              )}
            />
            <Item title="Version" right={(
              <span translate="no" className="machine text-meta text-muted-foreground">{beat ? beat.version : '-'}</span>
            )} />
            <Item title="Last command" right={(
              <span translate="no" className="machine text-meta text-muted-foreground">
                {last ? `${last.command} - ${last.status}` : '-'}
              </span>
            )} />
          </>
        )}
        {CONFIRMED.map((command) => {
          const Icon = ICON[command]
          return (
            <Item key={command} title={noun[command]} icon={<Icon aria-hidden="true" strokeWidth={1.75} />}
              disabled={busy} onClick={() => setConfirming(command)} />
          )
        })}
        {/* Update is a row drawn by hand (an Item has no place for a form), with
            Item's divider. The button sits on the input's own line and the
            hint under both: beside a field with a hint, a bottom-aligned
            button lines up with the hint, not with the box it acts on. */}
        <li className="group/item relative px-4 py-3">
          <span aria-hidden="true"
            className="pointer-events-none absolute left-4 right-0 top-0 h-px bg-border group-first/item:hidden" />
          <form onSubmit={(e) => { e.preventDefault(); if (tagOk && !busy) void send('update', tag.trim()) }}>
            <Field label="Tag" htmlFor={`wd-tag-${machine.id}`} hint="A release tag, e.g. v0.2.0">
              <div className="flex items-center gap-2">
                <Input id={`wd-tag-${machine.id}`} className="machine min-w-0 flex-1" value={tag} autoComplete="off"
                  autoCapitalize="off" spellCheck={false} onChange={(e) => setTag(e.target.value)} />
                <Button type="submit" variant="quiet" className="shrink-0" disabled={!tagOk || busy}>Update</Button>
              </div>
            </Field>
          </form>
        </li>
      </ItemGroup>
      {outcome && <Notice tone="idle">{outcome}</Notice>}
      {failed && <Notice>{failed}</Notice>}
      {confirming && (
        <Confirm
          title={`${noun[confirming]} the watchdog on ${machine.name}?`}
          detail={`The watchdog is what keeps the agent on ${machine.name} running.`}
          confirmLabel={`${noun[confirming]} watchdog`}
          onConfirm={() => void send(confirming)}
          onCancel={() => setConfirming(null)}
        />
      )}
    </div>
  )
}
