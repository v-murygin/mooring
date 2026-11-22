import { useId, useState } from 'react'
import type * as React from 'react'
import { ChevronRight } from 'lucide-react'

import { PanelCard } from '@/components/Surface'
import { SectionLabel } from '@/components/Section'
import { cn } from '@/lib/utils'
import type { Tone } from '@/lib/tone'

/** A `Section` that can be folded shut: the same drawing, plus a chevron, a summary and the
 *  fold. The heading wraps a real `<button>` (`aria-expanded`, `aria-controls`, 44px under a
 *  coarse pointer). The panel stays MOUNTED when closed (`hidden`, not `ui/collapsible`):
 *  children that poll must not stop when folded. Only the chevron moves;
 *  `transition-transform` is spelled out because index.css leaves transform out of its
 *  global `transition-property`. */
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
  /** Open the fold. It latches open on a false -> true change of this prop, since a later
   *  poll can make the content urgent; a reader's own open or shut is never overruled. */
  defaultOpen?: boolean
  /** A control on the heading line, OUTSIDE the trigger. It has to be outside:
   *  a button inside a button is not a thing the DOM has. */
  action?: React.ReactNode
  children: React.ReactNode
}) {
  const [open, setOpen] = useState(defaultOpen)
  // The rising edge of `defaultOpen`, caught during render rather than in an
  // effect: React re-runs this component with the new state before it touches
  // the DOM, so the fold never paints shut for a frame on the poll that opens
  // it. `wasDefaultOpen` tracks the PREVIOUS PROP and nothing else - comparing
  // `defaultOpen` against `open` instead would re-open, on every render, a fold
  // the reader had just pressed shut.
  const [wasDefaultOpen, setWasDefaultOpen] = useState(defaultOpen)
  if (defaultOpen !== wasDefaultOpen) {
    setWasDefaultOpen(defaultOpen)
    if (defaultOpen) setOpen(true)
  }
  const panelId = useId()

  return (
    <section className="flex flex-col gap-3">
      <div className="flex items-center gap-x-3">
        <div className="min-w-0 flex-1">
          <SectionLabel as={as}>
            <button
              type="button"
              aria-expanded={open}
              aria-controls={panelId}
              onClick={() => setOpen((was) => !was)}
              className="flex w-full items-center gap-2 rounded-sm text-left outline-none focus-visible:ring-2 focus-visible:ring-ring focus-visible:ring-offset-2 focus-visible:ring-offset-background coarse:min-h-11"
            >
              {/* Decorative. `aria-expanded` on the button already says open or
                  closed, and a screen reader announcing a chevron beside it says
                  the same thing twice in two vocabularies. */}
              <ChevronRight
                aria-hidden="true"
                className={cn('size-4 shrink-0 text-muted-foreground transition-transform duration-base ease-out', open && 'rotate-90')}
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
                  <span className="font-normal text-muted-foreground">{summary}</span>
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
