import { useId, useState } from 'react'
import type * as React from 'react'
import { ChevronRight } from 'lucide-react'

import { PanelCard } from '@/components/Surface'
import { SectionLabel } from '@/components/Section'
import { cn } from '@/lib/utils'
import type { Tone } from '@/lib/tone'

/** A `Section` that can be folded shut.
 *
 *  IT IS THE SAME DRAWING AS `Section`, ONE STEP FOLDED - same `<section>`, same
 *  `space-y-2`, same eyebrow from `SectionLabel`, same `PanelCard` under it. A
 *  page that mixes the two must not read as two design languages, so the only
 *  things this adds are a chevron, a summary and the fold itself. That is also
 *  why the eyebrow is not re-spelled here: `SectionLabel` owns the 31 sites that
 *  used to spell it four ways, and a second spelling in this file would be the
 *  32nd.
 *
 *  THE HEADING WRAPS A REAL `<button>`, which is the whole accessibility story.
 *  Enter, Space, the focus ring and the "button" announcement all come free from
 *  the element; `aria-expanded` says which way it is folded and `aria-controls`
 *  says what it folds. Nothing here re-implements a keypress. The button fills
 *  the heading row - a chevron alone is a 16px target on a screen the owner
 *  reads on a phone.
 *
 *  THE PANEL STAYS MOUNTED WHEN CLOSED. `ui/collapsible` unmounts, and that is
 *  precisely why it is not used here: collapsing is a LAYOUT decision, and a
 *  section whose children poll (`usePoll` is inside several of them) would stop
 *  fetching the moment it folded, which is a behaviour change dressed as a
 *  hierarchy change. Unmounting also drops closed content out of every existing
 *  `getByText`, and two screens' worth of tests read content this ranking now
 *  folds shut. So the panel is hidden by the `hidden` attribute: out of the
 *  accessibility tree, out of the tab order, still in the DOM. The known cost is
 *  that the browser's own Cmd+F does not reach a closed panel - `hidden` is
 *  `display: none`. That is the same cost the primitive has, paid for the two
 *  things the primitive cannot give back.
 *
 *  MOTION: the chevron and nothing else. `transition-transform` is spelled out
 *  because index.css names `transition-property` globally and transform is
 *  deliberately not on that list, so without this class the rotation is instant.
 *  The `prefers-reduced-motion` block in index.css already flattens every
 *  transition-duration to 0.01ms, so this needs no guard of its own. There is no
 *  height animation - the panel appears; "motion: almost none" is the rule and a
 *  sliding section on a screen that repolls every few seconds is the exception
 *  nobody asked for. */
export function Disclosure({
  title, as = 'h2', summary, tone, boxed = true, defaultOpen = false, action, children,
}: {
  title: string
  as?: 'h2' | 'h3'
  /** What is inside, said on the outside: "History (24)" answers whether opening
   *  it is worth it and "History" does not. Drawn open AND closed - it is a fact
   *  about the section either way, and hiding it on open would shift the title
   *  sideways every time the section is pressed. */
  summary?: React.ReactNode
  tone?: Tone
  boxed?: boolean
  /** Open the fold. A caller opens RISK for a task carrying risk flags and
   *  leaves it shut for one that does not.
   *
   *  IT LATCHES ON THE WAY OPEN AND NOT ON THE WAY SHUT - which is what keeps
   *  `default` honest in the name. Every screen using this returns `<Loading />`
   *  until its first payload lands, so the value is already known by the time
   *  this component exists; a first payload is not the last one, though. The
   *  task row repolls, `flags` is derived server-side from the `risk` text
   *  (`api._task_payload` calls `risk_flags(row["risk"])`), and an agent can
   *  rewrite that text in place. Read once and only once, a Risk fold that
   *  mounted unflagged would stay shut for the life of the page, and "a task
   *  marked SECURITY must never hide why" would hold only until the second
   *  payload. So a false -> true change forces it open.
   *
   *  The other direction is deliberately inert: a reader who opened this is not
   *  overruled by the next poll, and one who shut it is not made to shut it
   *  again. Only the prop's own rising edge moves anything. */
  defaultOpen?: boolean
  /** A control on the heading line, OUTSIDE the trigger. It has to be outside:
   *  a button inside a button is not a thing the DOM has. */
  action?: React.ReactNode
  children: React.ReactNode
}) {
  const [open, setOpen] = useState(defaultOpen)
  // The rising edge of `defaultOpen`, caught during render rather than in an
  // effect: React re-runs this component with the new state before it touches
  // the DOM, so the fold never paints shut for a frame on the poll that flags a
  // task. `wasDefaultOpen` tracks the PREVIOUS PROP and nothing else - comparing
  // `defaultOpen` against `open` instead would re-open, on every render, a fold
  // the reader had just pressed shut.
  const [wasDefaultOpen, setWasDefaultOpen] = useState(defaultOpen)
  if (defaultOpen !== wasDefaultOpen) {
    setWasDefaultOpen(defaultOpen)
    if (defaultOpen) setOpen(true)
  }
  const panelId = useId()

  return (
    <section className="space-y-2">
      <div className="flex items-center gap-x-3">
        <div className="min-w-0 flex-1">
          <SectionLabel as={as}>
            <button
              type="button"
              aria-expanded={open}
              aria-controls={panelId}
              onClick={() => setOpen((was) => !was)}
              /* `[text-transform:inherit]` is not decoration. Tailwind's preflight
                 makes form controls inherit font-family, size, weight, line-height
                 and colour precisely so a button reads as its surroundings - and it
                 does not list text-transform, so the UA's `none` wins inside the
                 `uppercase` heading. The eyebrow rendered PLAN beside "Risk", two
                 heading treatments one line apart, which is the drift composing
                 SectionLabel was meant to prevent. Inherit rather than re-spelling
                 `uppercase` here, so this follows SectionLabel if it ever changes. */
              className="flex w-full items-center gap-2 rounded-sm text-left [text-transform:inherit] outline-none focus-visible:ring-1 focus-visible:ring-ring"
            >
              {/* Decorative. `aria-expanded` on the button already says open or
                  closed, and a screen reader announcing a chevron beside it says
                  the same thing twice in two vocabularies. */}
              <ChevronRight
                aria-hidden="true"
                className={cn('size-3.5 shrink-0 transition-transform', open && 'rotate-90')}
              />
              <span className="min-w-0 truncate">{title}</span>
              {/* The bare space is load-bearing and the `gap-2` beside it is not
                  a substitute: a flex container ignores a whitespace-only text
                  node when it lays the row out, but the accessible name is built
                  from text content, so without it the button announces
                  "History(24)". The gap draws the space, this says it. */}
              {summary != null && (
                <>
                  {' '}
                  <span className="normal-case tracking-normal">{summary}</span>
                </>
              )}
            </button>
          </SectionLabel>
        </div>
        {action}
      </div>
      {/* `hidden` and not a class: it is the one hiding mechanism the
          accessibility tree, the tab order and jest-dom's `toBeVisible` all
          already agree about, and it needs no rule in index.css to work. */}
      <div id={panelId} hidden={!open}>
        {boxed ? <PanelCard tone={tone}>{children}</PanelCard> : children}
      </div>
    </section>
  )
}
