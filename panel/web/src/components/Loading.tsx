import { Skeleton } from '@/components/ui/skeleton'

/** The word, alone - or, for a list whose shape is known (sessions, machines), still rows
 *  with an `sr-only` word. `aria-live`, so a screen reader hears the wait. `what` is
 *  rendered verbatim, so it is sentence case. */
export function Loading({ what = 'Loading', level = 'page', count = 3 }: {
  what?: string
  level?: 'page' | 'block' | 'rows'
  count?: number
}) {
  if (level === 'rows') {
    return (
      <div role="status" aria-live="polite" className="flex flex-col gap-2">
        <span className="sr-only">{what}…</span>
        {Array.from({ length: count }, (_, i) => (
          <Skeleton key={i} aria-hidden="true" className="h-14 rounded-md" />
        ))}
      </div>
    )
  }
  return (
    <p
      role="status"
      aria-live="polite"
      className={
        level === 'page'
          ? 'p-6 text-center text-body text-muted-foreground'
          : 'text-meta text-muted-foreground'
      }
    >
      {what}…
    </p>
  )
}
