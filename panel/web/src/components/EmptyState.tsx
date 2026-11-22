import type * as React from 'react'
import type { LucideIcon } from 'lucide-react'

/** Nothing is here, and that is not a failure: never a tone, so an empty result can never
 *  look like an error. Happy's empty screen: a muted icon, one sentence, an optional
 *  `action`, and no box. */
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
