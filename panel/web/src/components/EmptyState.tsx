import type * as React from 'react'
import type { LucideIcon } from 'lucide-react'

/** Nothing is here, and that is not a failure.
 *
 *  It never takes a tone: an empty result must not be able to look like an
 *  error - "nothing waiting on you" is the panel's most dangerous screen if a refusal
 *  can produce the same drawing. It is also visibly not a row and not a form:
 *  centred, quiet, one sentence, an optional way out (`action`).
 *
 *  The hairline is not decoration. Ground -> well is about 1.2:1, so a block
 *  told apart by its fill alone is not there in one theme or the other; the
 *  1px border reads in both. The icon's tile carries the fill instead. */
export function EmptyState({ icon: Icon, action, children }: {
  icon?: LucideIcon
  action?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <div className="flex flex-col items-center gap-3 rounded-lg border border-border px-4 py-8 text-center">
      {Icon && (
        <span className="flex size-10 items-center justify-center rounded-lg bg-well text-muted-foreground">
          <Icon aria-hidden="true" strokeWidth={1.75} className="size-5" />
        </span>
      )}
      <p className="max-w-prose text-body text-muted-foreground text-pretty">{children}</p>
      {action}
    </div>
  )
}
