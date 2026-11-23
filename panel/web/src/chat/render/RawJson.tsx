import { useContext, useLayoutEffect, useRef, useState, useSyncExternalStore } from 'react'
import type * as React from 'react'
import { Braces, ChevronRight, type LucideIcon } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

import { FoldContext } from '../folds'

const noStore = () => () => {}

/** A collapsed row: a closed `<details>` whose body mounts only once opened, so a long
 *  transcript does not lay out every hidden payload. With an `icon` it is a compact activity
 *  row (Happy's ToolView) that opens into a card; without one, a small fold inside a tool's
 *  detail. With an `id` inside a chat, its state lives in the chat's `FoldStore`, so it
 *  survives the row's remount and "Collapse all"; otherwise the fold keeps its own. */
export function Fold({ id, icon: Icon, summary, trailing, title, action, className, children }: {
  id?: string
  icon?: LucideIcon
  summary: React.ReactNode
  trailing?: React.ReactNode
  title?: React.ReactNode
  action?: React.ReactNode
  className?: string
  children: () => React.ReactNode
}) {
  const context = useContext(FoldContext)
  const store = id === undefined ? null : context
  const [own, setOwn] = useState(false)
  const stored = useSyncExternalStore(
    store?.subscribe ?? noStore,
    () => (store !== null && id !== undefined && store.isOpen(id)),
  )
  const open = store ? stored : own
  const setOpen = (next: boolean) => {
    if (store && id !== undefined) store.set(id, next)
    else setOwn(next)
  }
  return (
    <details
      className={cn('min-w-0', className)}
      open={open}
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
export function RawJson({ id, title, note, value }: { id?: string; title: string; note?: string; value: unknown }) {
  return (
    <Fold
      id={id}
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
