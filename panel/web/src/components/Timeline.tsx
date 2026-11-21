import type { SessionEvent } from '@/api/sessions'
import { Fold, JsonBlock } from '@/chat/render/RawJson'
import { Disclosure } from '@/components/Disclosure'
import { EmptyState } from '@/components/EmptyState'

function newestFirst(a: SessionEvent, b: SessionEvent): number {
  return Date.parse(b.at) - Date.parse(a.at) || b.id - a.id
}

/** The session's events, newest first: type and time on one line, the payload
 *  folded under it. Folded by default - it is the record behind the screen,
 *  not what the screen is for. */
export function Timeline({ events }: { events: SessionEvent[] }) {
  const sorted = [...events].sort(newestFirst)
  return (
    <Disclosure title="Timeline" summary={`(${sorted.length})`}>
      {sorted.length === 0 ? (
        <EmptyState>No events yet.</EmptyState>
      ) : (
        <ol className="space-y-2">
          {sorted.map((event) => {
            const head = (
              <span className="flex min-w-0 flex-wrap items-baseline gap-x-3 text-meta">
                <span className="machine text-foreground">{event.type}</span>
                <time dateTime={event.at} className="machine text-muted-foreground">
                  {new Date(event.at).toLocaleString()}
                </time>
              </span>
            )
            const payload = event.payload && Object.keys(event.payload).length > 0
            return (
              <li key={event.id} className="min-w-0">
                {payload ? <Fold summary={head}>{() => <JsonBlock value={event.payload} />}</Fold> : head}
              </li>
            )
          })}
        </ol>
      )}
    </Disclosure>
  )
}
