import { ApiError } from '@/api/client'
import { getHealth } from '@/api/machines'
import { Age } from '@/components/Age'
import { Banner } from '@/components/Banner'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { PageHeader, PageShell } from '@/components/PageShell'
import { Section } from '@/components/Section'
import { StateChip } from '@/components/StateChip'
import { secondsLabel } from '@/lib/age'
import { usePoll } from '@/usePoll'

export function Health() {
  const { data, error, stale } = usePoll(getHealth)
  const kind = error instanceof ApiError && error.status === 503 ? 'misconfigured' : 'unreachable'
  return (
    <PageShell>
      <div className="space-y-6">
        <PageHeader title="Health" />
        {error && <Banner kind={data ? 'stale' : kind} />}
        {!error && stale && data && <Banner kind="stale" />}
        {!data && !error && <Loading />}
        {data && (
          <>
            <Section title="core" tone={data.core.ok ? undefined : 'bad'}>
              <dl className="grid grid-cols-[auto_1fr] gap-x-4 gap-y-1 text-body">
                <dt className="text-muted-foreground">Status</dt>
                <dd>
                  {data.core.ok
                    ? <StateChip label="ok" tone="good" glyph="✓" />
                    : <StateChip label="not ok" tone="bad" glyph="✗" />}
                </dd>
                <dt className="text-muted-foreground">Database</dt>
                <dd className="machine">{data.core.db}</dd>
                <dt className="text-muted-foreground">Outbox undelivered</dt>
                <dd className="machine">{data.core.outbox_undelivered}</dd>
                <dt className="text-muted-foreground">Oldest undelivered</dt>
                <dd className="machine">
                  {data.core.outbox_oldest_age_seconds === null
                    ? '-' : secondsLabel(data.core.outbox_oldest_age_seconds)}
                </dd>
              </dl>
            </Section>
            <Section title="Machines" boxed={data.machines !== null}>
              {data.machines === null ? (
                <Notice tone="warn">The machine list could not be read, so nothing is known about the machines.</Notice>
              ) : data.machines.length === 0 ? (
                <p className="text-body text-muted-foreground">No machines yet.</p>
              ) : (
                <ul className="space-y-1">
                  {data.machines.map((m) => (
                    <li key={m.machine_id} className="flex flex-wrap items-center gap-x-3 gap-y-1 text-body">
                      <span className="machine">{m.name}</span>
                      {m.online
                        ? <StateChip label="online" tone="good" glyph="✓" />
                        : <StateChip label="offline" tone="warn" glyph="!" />}
                      <span className="text-muted-foreground">last heartbeat <Age iso={m.last_seen_at} /></span>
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
