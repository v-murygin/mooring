import { useLayoutEffect, useRef, useState } from 'react'
import type * as React from 'react'
import { Braces, ChevronRight, type LucideIcon } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

/** A collapsed row: a closed `<details>` whose body is mounted only once it is
 *  opened, so a long transcript does not lay out every hidden payload. Every
 *  fold in the chat is one of these - raw entries, attachments, thinking, the
 *  compaction summary and the tool rows.
 *
 *  With an `icon` it is a compact activity row (Happy's ToolView): a 20px icon,
 *  a one-line label and the `trailing` status, with no chevron and no tile.
 *  Opened, its body is a card under the row: a header strip on the well with
 *  the icon, the full `title` (the summary when there is none) and an
 *  `action`, then the body. A card inside a card takes a hairline, since both
 *  sit on the card plane. Without an icon it is a small fold inside a tool's
 *  detail (a long error, a subagent's result). */
export function Fold({ icon: Icon, summary, trailing, title, action, className, children }: {
  icon?: LucideIcon
  summary: React.ReactNode
  trailing?: React.ReactNode
  title?: React.ReactNode
  action?: React.ReactNode
  className?: string
  children: () => React.ReactNode
}) {
  const [open, setOpen] = useState(false)
  return (
    <details
      className={cn('min-w-0', className)}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary
        className={cn(
          'flex min-w-0 cursor-pointer list-none items-center rounded-md outline-none focus-visible:ring-2 focus-visible:ring-ring [&::-webkit-details-marker]:hidden',
          Icon
            ? 'min-h-7 gap-2.5 px-2 py-0.5 hover:bg-well active:opacity-70 coarse:min-h-11'
            : 'min-h-8 gap-2 coarse:min-h-11',
        )}
      >
        {Icon && (
          <span data-slot="row-icon" className="flex size-5 shrink-0 items-center justify-center text-muted-foreground">
            <Icon aria-hidden="true" strokeWidth={1.75} className="size-[1.125rem]" />
          </span>
        )}
        <span className="flex min-w-0 flex-1 items-center gap-2">{summary}</span>
        {trailing}
        {!Icon && (
          <ChevronRight
            aria-hidden="true"
            strokeWidth={1.75}
            className="size-4 shrink-0 text-muted-foreground transition-transform duration-base ease-out [details[open]>summary>&]:rotate-90"
          />
        )}
      </summary>
      {open ? (
        Icon ? (
          <div
            data-slot="tool-card"
            className="mb-1.5 mt-1 min-w-0 overflow-hidden rounded-lg bg-card [[data-slot=tool-card]_&]:border-hairline [[data-slot=tool-card]_&]:border-border"
          >
            <div className="flex min-w-0 items-start gap-2.5 bg-well px-3 py-2">
              <Icon aria-hidden="true" strokeWidth={1.75} className="mt-0.5 size-4 shrink-0 text-muted-foreground" />
              <div className="min-w-0 flex-1 text-meta">{title ?? summary}</div>
              {action}
            </div>
            <div className="flex min-w-0 flex-col gap-2 p-3">{children()}</div>
          </div>
        ) : (
          <div className="mt-1 min-w-0">{children()}</div>
        )
      ) : null}
    </details>
  )
}

/** A block held to `max` (a max-height class) with "Show all" under it when
 *  its content runs past - a long diff, a long command output. Whether it runs
 *  past is measured after each draw, so nothing is cut that fits. `fade` is a
 *  `from-*` class of the block's own fill, for a gradient over the cut edge. */
export function Clamp({ max, className, fade, children }: {
  max: string
  className?: string
  fade?: string
  children: React.ReactNode
}) {
  const box = useRef<HTMLDivElement>(null)
  const [all, setAll] = useState(false)
  const [over, setOver] = useState(false)
  useLayoutEffect(() => {
    const el = box.current
    if (el && !all) setOver(el.scrollHeight > el.clientHeight + 1)
  }, [children, all, max])
  const cut = over && !all
  return (
    <>
      <div className="relative min-w-0">
        <div ref={box} className={cn('min-w-0', !all && cn(max, 'overflow-y-hidden'), className)}>
          {children}
        </div>
        {cut && fade && (
          <span aria-hidden="true" className={cn('pointer-events-none absolute inset-x-0 bottom-0 h-12 bg-gradient-to-t to-transparent', fade)} />
        )}
      </div>
      {cut && (
        <Button type="button" variant="ghost" size="sm" className="self-start" onClick={() => setAll(true)}>
          Show all
        </Button>
      )}
    </>
  )
}

/** A value as indented JSON in its own scrolling box. */
export function JsonBlock({ value }: { value: unknown }) {
  const text = typeof value === 'string' ? value : JSON.stringify(value, null, 2)
  return (
    <pre className="max-h-96 overflow-auto whitespace-pre rounded-md bg-well p-3 font-mono text-meta">
      {text}
    </pre>
  )
}

/** A transcript line the chat does not draw as a message, titled by its entry
 *  type and why it is raw: an `unknown` type, a `hidden` one (debug only) or
 *  an `unparsed` line. Never toned as an error: it is debris, not a failure. */
export function RawJson({ title, note, value }: { title: string; note?: string; value: unknown }) {
  return (
    <Fold
      icon={Braces}
      summary={
        <span className="min-w-0 truncate text-body text-muted-foreground">
          <span className="machine" translate="no">{title}</span>
          {note ? ` - ${note}` : null}
        </span>
      }
    >
      {() => <JsonBlock value={value} />}
    </Fold>
  )
}
