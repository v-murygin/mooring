import type { SessionEvent } from '@/api/sessions'
import { Fold, JsonBlock } from '@/chat/render/RawJson'
import { Age } from '@/components/Age'
import { Disclosure } from '@/components/Disclosure'
import { EmptyState } from '@/components/EmptyState'
import { Lamp } from '@/components/Lamp'
import { statusTone } from '@/lib/tone'

function newestFirst(a: SessionEvent, b: SessionEvent): number {
  return Date.parse(b.at) - Date.parse(a.at) || b.id - a.id
}

/** The session's events, newest first, as a vertical line of lamps: the
 *  event's type in the tone of the state it names (idle for any other word),
 *  how long ago, and the exact time in the DOM and in the event's line. The
 *  payload is folded under it. Folded by default - it is the record behind
 *  the screen, not what the screen is for. It is the last group of Session
 *  info: an `h3` under "Session info", its list in a card like the groups
 *  above it. */
export function Timeline({ events }: { events: SessionEvent[] }) {
  const sorted = [...events].sort(newestFirst)
  return (
    <Disclosure title="Timeline" as="h3" summary={`(${sorted.length})`}>
      {sorted.length === 0 ? (
        <EmptyState>No events yet.</EmptyState>
      ) : (
        <ol className="flex flex-col">
          {sorted.map((event, i) => {
            const head = (
              <span className="flex min-w-0 flex-wrap items-baseline gap-x-2 text-meta">
                <span className="machine text-foreground" translate="no">{event.type}</span>
                <Age iso={event.at} />
                <span className="sr-only">{new Date(event.at).toLocaleString()}</span>
              </span>
            )
            const payload = event.payload && Object.keys(event.payload).length > 0
            return (
              <li key={event.id} className="relative flex min-w-0 gap-3 pb-3 last:pb-0">
                {/* The line joining the lamps; the last event has none below it. */}
                {i < sorted.length - 1 && (
                  <span aria-hidden="true" className="absolute bottom-0 left-[3px] top-4 w-px bg-border" />
                )}
                <span className="flex h-5 shrink-0 items-center">
                  <Lamp tone={statusTone(event.type)} />
                </span>
                <div className="min-w-0 flex-1">
                  {payload ? <Fold summary={head}>{() => <JsonBlock value={event.payload} />}</Fold> : head}
                </div>
              </li>
            )
          })}
        </ol>
      )}
    </Disclosure>
  )
}
