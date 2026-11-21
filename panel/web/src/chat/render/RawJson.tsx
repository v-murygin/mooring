import { useState } from 'react'
import type * as React from 'react'
import { ChevronRight } from 'lucide-react'

import { cn } from '@/lib/utils'

/** A collapsed row: a closed `<details>` whose body is mounted only once it is
 *  opened, so a long transcript does not lay out every hidden payload. Every
 *  fold in the chat is one of these - raw entries, attachments, thinking, the
 *  compaction summary and the tool cards. */
export function Fold({ summary, className, children }: {
  summary: React.ReactNode
  className?: string
  children: () => React.ReactNode
}) {
  const [open, setOpen] = useState(false)
  return (
    <details
      className={cn('group min-w-0', className)}
      onToggle={(event) => setOpen(event.currentTarget.open)}
    >
      <summary className="flex min-w-0 cursor-pointer list-none items-center gap-2 rounded-sm outline-none focus-visible:ring-1 focus-visible:ring-ring [&::-webkit-details-marker]:hidden">
        <ChevronRight
          aria-hidden="true"
          className="size-3.5 shrink-0 text-muted-foreground transition-transform group-open:rotate-90"
        />
        {summary}
      </summary>
      {open ? <div className="mt-2 min-w-0">{children()}</div> : null}
    </details>
  )
}

/** A value as indented JSON in its own scrolling box. */
export function JsonBlock({ value }: { value: unknown }) {
  const text = typeof value === 'string' ? value : JSON.stringify(value, null, 2)
  return (
    <pre className="max-h-96 overflow-auto whitespace-pre rounded-md border border-border bg-well p-2 font-mono text-meta">
      {text}
    </pre>
  )
}

/** A transcript line the chat does not draw as a message, titled by its entry
 *  type and why it is raw: an `unknown` type, a `hidden` one (debug only) or
 *  an `unparsed` line. */
export function RawJson({ title, note, value }: { title: string; note?: string; value: unknown }) {
  return (
    <Fold
      summary={
        <span className="min-w-0 truncate text-meta text-muted-foreground">
          <span className="machine">{title}</span>
          {note ? ` - ${note}` : null}
        </span>
      }
    >
      {() => <JsonBlock value={value} />}
    </Fold>
  )
}
