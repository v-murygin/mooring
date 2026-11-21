import { Skeleton } from '@/components/ui/skeleton'

/** The word, alone - or, for a list whose shape is known, still rows.
 *
 *  `page` and `block` are one honest line (`page` centred, as Happy's small
 *  loading state is). `rows` is for the two lists whose
 *  shape is certain before the data lands (sessions, machines): `count` still
 *  blocks in the well colour, no shimmer, so nothing promises a shape nobody
 *  knows and nothing moves on a screen that is only waiting. The word is still
 *  there for a screen reader, `sr-only`.
 *
 *  `aria-live` is the point: without it a screen-reader user gets silence
 *  between the request and the data.
 *
 *  `what` is rendered verbatim, so it is sentence case and the default is too:
 *  a lowercase word here reads as a typo next to the capitalised phrases the
 *  screens pass, and the component cannot capitalise for the caller without
 *  mangling any name that is deliberately lowercase. */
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
