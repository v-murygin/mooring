import type * as React from 'react'

import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

/** A row's own action as an icon (send a test, replace, remove), at the right of a settings
 *  row: named by `label`, its tooltip `hint` or the label. `pressed` makes it a switch. */
export function IconAction({ label, hint, onClick, disabled, destructive = false, pressed, children }: {
  label: string
  hint?: string
  onClick: () => void
  disabled?: boolean
  destructive?: boolean
  pressed?: boolean
  children: React.ReactNode
}) {
  return (
    <Button
      type="button"
      variant="ghost"
      size="icon"
      aria-label={label}
      aria-pressed={pressed}
      title={hint ?? label}
      disabled={disabled}
      onClick={onClick}
      className={cn(
        'size-9 shrink-0 rounded-full text-muted-foreground hover:text-foreground coarse:size-11 [&_svg]:size-[18px]',
        'aria-pressed:text-foreground',
        destructive && 'hover:text-destructive',
      )}
    >
      {children}
    </Button>
  )
}
