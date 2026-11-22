import type * as React from 'react'
import { CircleHelp } from 'lucide-react'

import { Label } from '@/components/ui/label'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'

/** A label over a control. `hint` is `text-muted-foreground`: a hint is a fact, and the
 *  subtle token carries no text. `help` is a popover for a RULE, never a `title` (a phone
 *  cannot reach one). With `htmlFor` the label points at the control, else it wraps it;
 *  label text is a test contract. The help trigger is a SIBLING of the label, or opening it
 *  would click the control. `invalid` sets `data-invalid` and the bad hint colour. */
export function Field({ label, hint, help, htmlFor, invalid, children }: {
  label: string
  hint?: string
  help?: React.ReactNode
  htmlFor?: string
  invalid?: boolean
  children: React.ReactNode
}) {
  const text = <span className="text-meta font-medium text-muted-foreground">{label}</span>
  return (
    <div data-invalid={invalid || undefined} className="group flex flex-col gap-1.5">
      <div className="flex items-start gap-1">
        {htmlFor ? (
          <div className="flex min-w-0 flex-1 flex-col gap-1.5">
            <Label htmlFor={htmlFor}>{text}</Label>
            {children}
          </div>
        ) : (
          <Label className="flex min-w-0 flex-1 flex-col gap-1.5">
            {text}
            {children}
          </Label>
        )}
        {help && (
          <Popover>
            <PopoverTrigger
              type="button"
              aria-label={`about ${label}`}
              className="relative inline-flex size-6 shrink-0 items-center justify-center rounded-full text-muted-foreground after:absolute after:-inset-2.5 after:content-[''] hover:bg-well hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
            >
              <CircleHelp aria-hidden="true" strokeWidth={1.75} className="size-4" />
            </PopoverTrigger>
            <PopoverContent className="text-meta">{help}</PopoverContent>
          </Popover>
        )}
      </div>
      {hint && (
        <p className="text-meta text-muted-foreground group-data-[invalid]:text-destructive">{hint}</p>
      )}
    </div>
  )
}
