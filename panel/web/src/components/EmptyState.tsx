import type * as React from 'react'
import type { LucideIcon } from 'lucide-react'

/** Nothing is here, and that is not a failure.
 *
 *  It never takes a tone: an empty result must not be able to look like an
 *  error - "nothing waiting on you" is the panel's most dangerous screen if a refusal
 *  can produce the same drawing. It is also visibly not a row and not a form:
 *  centred, quiet, one sentence, an optional way out (`action`, a `pill`).
 *
 *  Happy's empty screen: no box at all - a 48px muted icon, the sentence at
 *  `lead`, the action under it. With no fill and no border there is nothing
 *  that could be read as a card or a row. */
export function EmptyState({ icon: Icon, action, children }: {
  icon?: LucideIcon
  action?: React.ReactNode
  children: React.ReactNode
}) {
  return (
    <div className="flex flex-col items-center gap-3 px-4 py-10 text-center">
      {Icon && <Icon aria-hidden="true" strokeWidth={1.5} className="size-12 text-muted-foreground" />}
      <p className="max-w-prose text-lead text-muted-foreground text-pretty">{children}</p>
      {action}
    </div>
  )
}
