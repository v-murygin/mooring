import { useState } from 'react'

import { watchdogCommand, watchdogStatus, type Machine, type WatchdogCommand } from '@/api/machines'
import { Age } from '@/components/Age'
import { Confirm } from '@/components/Confirm'
import { Field } from '@/components/Field'
import { Lamp } from '@/components/Lamp'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { Section } from '@/components/Section'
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

/** The watchdog on one machine: its beat, its last command, and the four
 *  commands. Rendered only for a machine whose `has_watchdog` is true. */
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
    <Section title="Watchdog" as="h3" boxed={false}>
      <div className="flex flex-col gap-3 rounded-md border border-border p-3">
        {error && !data && <Notice>{error.message}</Notice>}
        {!error && !data && <Loading what="Reading the watchdog" level="block" />}
        {data && (
          <dl className="grid grid-cols-[auto_1fr] items-center gap-x-4 gap-y-1 text-body">
            <dt className="text-muted-foreground">Last beat</dt>
            <dd className="flex items-center gap-2">
              <Lamp tone={beat ? (stale ? 'warn' : 'good') : 'idle'} hollow={!beat} />
              {beat ? <Age iso={beat.at} warnAfterMin={2} seconds /> : 'never'}
            </dd>
            <dt className="text-muted-foreground">Version</dt>
            <dd className="machine">{beat ? beat.version : '-'}</dd>
            <dt className="text-muted-foreground">Last command</dt>
            <dd className="machine">{last ? `${last.command} - ${last.status}` : '-'}</dd>
          </dl>
        )}
        <div className="inline-flex max-w-full gap-1 self-start rounded-md bg-well p-1">
          {CONFIRMED.map((command) => (
            <Button key={command} variant="ghost" size="sm" disabled={busy}
              className="hover:bg-surface" onClick={() => setConfirming(command)}>
              {noun[command]}
            </Button>
          ))}
        </div>
        {/* Update sits on the input's own line, and the hint goes under both:
            beside a field with a hint, a bottom-aligned button lines up with
            the hint, not with the box it acts on. */}
        <form onSubmit={(e) => { e.preventDefault(); if (tagOk && !busy) void send('update', tag.trim()) }}>
          <Field label="Tag" htmlFor={`wd-tag-${machine.id}`} hint="A release tag, e.g. v0.2.0">
            <div className="flex items-center gap-2">
              <Input id={`wd-tag-${machine.id}`} className="machine min-w-0 flex-1" value={tag} autoComplete="off"
                autoCapitalize="off" spellCheck={false} onChange={(e) => setTag(e.target.value)} />
              <Button type="submit" variant="soft" className="shrink-0" disabled={!tagOk || busy}>Update</Button>
            </div>
          </Field>
        </form>
        {outcome && <Notice tone="idle">{outcome}</Notice>}
        {failed && <Notice>{failed}</Notice>}
      </div>
      {confirming && (
        <Confirm
          title={`${noun[confirming]} the watchdog on ${machine.name}?`}
          detail={`The watchdog is what keeps the agent on ${machine.name} running.`}
          confirmLabel={`${noun[confirming]} watchdog`}
          onConfirm={() => void send(confirming)}
          onCancel={() => setConfirming(null)}
        />
      )}
    </Section>
  )
}
