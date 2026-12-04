import { Monitor } from 'lucide-react'

import { ApiError } from '@/api/client'
import { getHealth, reachable, reachWord } from '@/api/machines'
import { Age } from '@/components/Age'
import { Banner } from '@/components/Banner'
import { Item, ItemGroup } from '@/components/ItemGroup'
import { Lamp } from '@/components/Lamp'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { PageHeader, PageShell } from '@/components/PageShell'
import { secondsLabel } from '@/lib/age'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { usePoll } from '@/usePoll'

// An outbox that is not empty and has been waiting longer than this is the
// kind of thing the owner should look at (presentation only: the numbers are
// core's, unchanged).
const OUTBOX_WARN_SECONDS = 5 * 60

export function Health() {
  const { data, error, stale } = usePoll(getHealth)
  const wide = useMediaQuery('(min-width: 768px)')
  const kind = error instanceof ApiError && error.status === 503 ? 'misconfigured' : 'unreachable'
  const outboxWarn = data !== undefined && data !== null
    && data.core.outbox_undelivered > 0
    && (data.core.outbox_oldest_age_seconds ?? 0) > OUTBOX_WARN_SECONDS
  return (
    <PageShell>
      <div className="flex flex-col gap-6">
        {/* Health has no tab on a phone: Settings leads here, and back goes there. */}
        <PageHeader title="Health" back={wide ? undefined : { to: '/settings', label: 'Settings' }} />
        {error && <Banner kind={data ? 'stale' : kind} />}
        {!error && stale && data && <Banner kind="stale" />}
        {!data && !error && <Loading what="Loading health" level="rows" count={2} />}
        {data && (
          <>
            <ItemGroup title="Core">
              <Item
                icon={<Lamp tone={data.core.ok ? 'good' : 'bad'} size="md" />}
                title={<span role="heading" aria-level={3}>{data.core.ok ? 'core ok' : 'core not ok'}</span>} />
              <Item title="Database" detail={<span className="machine text-foreground">{data.core.db}</span>} />
            </ItemGroup>
            <ItemGroup title="Outbox">
              <Item
                title="Undelivered"
                subtitle={outboxWarn ? 'Waiting longer than 5 minutes' : undefined}
                right={outboxWarn ? <Lamp tone="warn" size="md" /> : undefined}
                detail={<span className="text-foreground">{data.core.outbox_undelivered}</span>} />
              <Item
                title="Oldest undelivered"
                detail={<span className="text-foreground">
                  {data.core.outbox_oldest_age_seconds === null
                    ? '-' : secondsLabel(data.core.outbox_oldest_age_seconds)}
                </span>} />
            </ItemGroup>
            {data.machines === null ? (
              <Notice tone="warn">The machine list could not be read, so nothing is known about the machines.</Notice>
            ) : (
              <ItemGroup title="Machines">
                {data.machines.length === 0 ? (
                  <Item title={<span className="text-muted-foreground">No machines yet.</span>} />
                ) : data.machines.map((m) => (
                  <Item key={m.machine_id}
                    icon={<Monitor aria-hidden="true" strokeWidth={1.75} />}
                    title={<span translate="no">{m.name}</span>}
                    subtitle={
                      <span className="inline-flex items-center gap-1.5">
                        <Lamp tone={reachable(m) ? 'good' : m.asleep ? 'idle' : 'warn'} hollow={!reachable(m)} />
                        {reachWord(m)}
                      </span>}
                    detail={<>last heartbeat <Age iso={m.last_seen_at} seconds /></>} />
                ))}
              </ItemGroup>
            )}
          </>
        )}
      </div>
    </PageShell>
  )
}
