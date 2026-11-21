import type * as React from 'react'
import { CircleHelp } from 'lucide-react'

import { Label } from '@/components/ui/label'
import { Popover, PopoverContent, PopoverTrigger } from '@/components/ui/popover'

/** A label over a control. 18 sites picked their label colour per file rather
 *  than per meaning.
 *
 *  `hint` is `text-muted-foreground`, NOT `text-subtle`: a hint is the
 *  short-form rule for the control it sits under, and a rule is a fact. The
 *  subtle token carries no text at all - it is for decoration (DESIGN.md 2.3).
 *
 *  `help` is where a RULE goes - which roots a session's folder must sit under -
 *  as opposed to a consequence, which is what `hint` is for. It is a popover and
 *  not a `title`, because no `title` attribute carries a fact anywhere in this
 *  panel: the stated reader is on a phone, where a title is unreachable.
 *
 *  With `htmlFor` the label points at the control; without it the label WRAPS
 *  the control, which associates the two implicitly. Both shapes answer
 *  `getByLabelText`, and tests read these label strings - so a label's text is a
 *  contract, not copy.
 *
 *  The help trigger is a SIBLING of the label and never a descendant of it: a
 *  button inside a label is also a click on the labelled control, so opening the
 *  help would have focused - and on a checkbox, toggled - the field it was
 *  explaining. The trigger draws at 24px and answers a 44px square: its
 *  `after:` box is the target, so it does not push the label row apart.
 *
 *  `invalid` puts `data-invalid` on the field and turns the hint to the bad
 *  colour; the control states it itself with `aria-invalid`, which Input,
 *  Textarea and the Select trigger draw. */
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
