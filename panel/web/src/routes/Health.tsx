import { Wifi, WifiOff } from 'lucide-react'

import { ApiError } from '@/api/client'
import { getHealth } from '@/api/machines'
import { Age } from '@/components/Age'
import { Banner } from '@/components/Banner'
import { Lamp } from '@/components/Lamp'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { PageHeader, PageShell } from '@/components/PageShell'
import { Section } from '@/components/Section'
import { StateChip } from '@/components/StateChip'
import { PanelCard } from '@/components/Surface'
import { secondsLabel } from '@/lib/age'
import { usePoll } from '@/usePoll'

// An outbox that is not empty and has been waiting longer than this is the
// kind of thing the owner should look at (presentation only: the numbers are
// core's, unchanged).
const OUTBOX_WARN_SECONDS = 5 * 60

export function Health() {
  const { data, error, stale } = usePoll(getHealth)
  const kind = error instanceof ApiError && error.status === 503 ? 'misconfigured' : 'unreachable'
  const outboxWarn = data !== undefined && data !== null
    && data.core.outbox_undelivered > 0
    && (data.core.outbox_oldest_age_seconds ?? 0) > OUTBOX_WARN_SECONDS
  return (
    <PageShell>
      <div className="flex flex-col gap-6">
        <PageHeader title="Health" />
        {error && <Banner kind={data ? 'stale' : kind} />}
        {!error && stale && data && <Banner kind="stale" />}
        {!data && !error && <Loading what="Loading health" level="rows" count={2} />}
        {data && (
          <>
            <div className="grid grid-cols-1 gap-4 md:grid-cols-2">
              <PanelCard as="section" tone={data.core.ok ? undefined : 'bad'} className="flex flex-col gap-1">
                <div className="flex items-center gap-2.5">
                  <Lamp tone={data.core.ok ? 'good' : 'bad'} size="md" />
                  <h2 className="text-title">{data.core.ok ? 'core ok' : 'core not ok'}</h2>
                </div>
                <p className="text-meta text-muted-foreground">
                  Database <span className="machine text-foreground">{data.core.db}</span>
                </p>
              </PanelCard>
              <PanelCard as="section" tone={outboxWarn ? 'warn' : undefined} className="flex flex-col gap-1">
                <h2 className="text-meta font-medium text-muted-foreground">Outbox</h2>
                <p className="flex items-baseline gap-2">
                  <span className="num text-display">{data.core.outbox_undelivered}</span>
                  <span className="text-body text-muted-foreground">undelivered</span>
                </p>
                <p className="text-meta text-muted-foreground">
                  Oldest undelivered{' '}
                  <span className="num text-foreground">
                    {data.core.outbox_oldest_age_seconds === null
                      ? '-' : secondsLabel(data.core.outbox_oldest_age_seconds)}
                  </span>
                </p>
              </PanelCard>
            </div>
            <Section title="Machines" boxed={false}>
              {data.machines === null ? (
                <Notice tone="warn">The machine list could not be read, so nothing is known about the machines.</Notice>
              ) : data.machines.length === 0 ? (
                <p className="text-body text-muted-foreground">No machines yet.</p>
              ) : (
                <ul className="divide-y divide-border rounded-lg border border-border bg-surface">
                  {data.machines.map((m) => (
                    <li key={m.machine_id} className="flex flex-wrap items-center gap-x-3 gap-y-1 px-4 py-3">
                      <Lamp tone={m.online ? 'good' : 'warn'} hollow={!m.online} />
                      <span className="min-w-0 break-words text-body font-medium" translate="no">{m.name}</span>
                      {m.online
                        ? <StateChip label="online" tone="good" icon={Wifi} />
                        : <StateChip label="offline" tone="warn" icon={WifiOff} />}
                      <span className="ml-auto text-meta text-muted-foreground">
                        last heartbeat <Age iso={m.last_seen_at} seconds />
                      </span>
                    </li>
                  ))}
                </ul>
              )}
            </Section>
          </>
        )}
      </div>
    </PageShell>
  )
}
