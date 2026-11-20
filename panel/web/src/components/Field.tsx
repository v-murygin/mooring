import type * as React from 'react'

import { Label } from '@/components/ui/label'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'

/** A label over a control. 18 sites picked their label colour per file rather
 *  than per meaning.
 *
 *  `hint` is `text-muted-foreground`, NOT `text-subtle`: a hint is the
 *  short-form rule for the control it sits under, and a rule is a fact. The
 *  subtle token may only carry something already stated somewhere else.
 *
 *  `help` is where a RULE goes - cron syntax, the two-repo ordering - as opposed
 *  to a consequence, which is what `hint` is for. It is a popover and not a
 *  `title`, because no `title` attribute carries a fact anywhere in this panel:
 *  the stated reader is on a phone, where a title is unreachable.
 *
 *  With `htmlFor` the label points at the control; without it the label WRAPS
 *  the control, which associates the two implicitly. Both shapes answer
 *  `getByLabelText`, and five test files read these label strings - so a label's
 *  text is a contract, not copy.
 *
 *  The help trigger is a SIBLING of the label and never a descendant of it: a
 *  button inside a label is also a click on the labelled control, so opening the
 *  cron help would have focused - and on a checkbox, toggled - the field it was
 *  explaining. */
export function Field({ label, hint, help, htmlFor, children }: {
  label: string
  hint?: string
  help?: React.ReactNode
  htmlFor?: string
  children: React.ReactNode
}) {
  const text = <span className="text-body text-muted-foreground">{label}</span>
  return (
    <div className="space-y-1">
      <div className="flex items-baseline gap-1">
        {htmlFor ? (
          <div className="min-w-0 flex-1 space-y-1">
            <Label htmlFor={htmlFor}>{text}</Label>
            {children}
          </div>
        ) : (
          <Label className="block min-w-0 flex-1 space-y-1">
            {text}
            {children}
          </Label>
        )}
        {help && (
          <Popover>
            <PopoverTrigger
              type="button"
              aria-label={`about ${label}`}
              className="shrink-0 rounded-full border border-border px-1.5 text-eyebrow text-muted-foreground focus-visible:outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              ?
            </PopoverTrigger>
            <PopoverContent className="text-meta">{help}</PopoverContent>
          </Popover>
        )}
      </div>
      {hint && <p className="text-meta text-muted-foreground">{hint}</p>}
    </div>
  )
}
