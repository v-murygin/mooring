import type * as React from 'react'

import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

/** A pressed/unpressed pill (a filter, the Debug switch, a recent folder); a choice of one
 *  out of a few is `Segmented`. `aria-pressed:`, NOT `data-[pressed]:` (which compiles to an
 *  attribute this never sets). The fill is `primary`, not `well` (about 1.2:1 against the
 *  page). The accessible name keeps its words in BOTH states: append a tick, never replace. */
export function Toggle({ pressed, onToggle, children, size = 'default', className }: {
  pressed: boolean
  onToggle: () => void
  children: React.ReactNode
  size?: 'default' | 'sm'
  className?: string
}) {
  return (
    <Button
      type="button"
      variant="outline"
      size={size}
      aria-pressed={pressed}
      onClick={onToggle}
      className={cn('rounded-full aria-pressed:border-primary aria-pressed:bg-primary aria-pressed:text-primary-foreground aria-pressed:hover:bg-primary/90', className)}
    >
      {children}
    </Button>
  )
}
