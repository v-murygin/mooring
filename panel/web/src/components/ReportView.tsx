import { useLayoutEffect, useRef, useState } from 'react'

import type { SessionDetail } from '@/api/sessions'
import { Markdown } from '@/chat/render/Markdown'
import { Fold, JsonBlock } from '@/chat/render/RawJson'
import { StatusChip } from '@/components/StatusChip'
import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'

type Attachment = { name: string; status?: string; dropped?: string }

function named(value: unknown): value is Attachment {
  return !!value && typeof value === 'object' && typeof (value as Attachment).name === 'string'
}

/** The session's final report (`wm report`): its status, the summary as
 *  markdown, and the attached checks - by name and status where the agent gave
 *  them, otherwise as collapsed JSON, so an attachment of any shape still
 *  reads. Nothing when the session never reported.
 *
 *  Two placements: in Session info in full, as a group (its title over a card),
 *  and in an ended session's dock as a `compact` preview - three lines of the
 *  summary and "Show all", which opens the rest in place (the dock scrolls
 *  it). Its heading is an `h3` in both: under "Session info" and under the
 *  dock's "Ended" line. */
export function ReportView({ session, compact = false }: {
  session: SessionDetail['session']
  compact?: boolean
}) {
  const { report, report_status: status, report_attachments: attachments } = session
  const list = Array.isArray(attachments) ? attachments : []
  const [expanded, setExpanded] = useState(false)
  const [clipped, setClipped] = useState(false)
  const body = useRef<HTMLDivElement>(null)
  const short = compact && !expanded

  // Whether the three-line preview hides anything: read after layout, never
  // in render. A summary that fits gets no "Show all".
  useLayoutEffect(() => {
    const el = body.current
    setClipped(!!el && short && el.scrollHeight > el.clientHeight + 1)
  }, [short, report])

  if (!report && !status && list.length === 0) return null
  return (
    <section className={cn('flex min-w-0 flex-col', compact ? 'gap-2' : 'gap-1.5')}>
      <div className={cn('flex flex-wrap items-center justify-between gap-x-3 gap-y-1', !compact && 'px-4')}>
        <h3 className={compact ? 'text-body font-semibold text-foreground' : 'text-meta font-medium text-muted-foreground'}>
          Report
        </h3>
        {status && <StatusChip status={status} />}
      </div>
      <div className={cn('flex min-w-0 flex-col gap-3', !compact && 'rounded-lg bg-card p-4')}>
        {report ? (
          <div
            ref={body}
            className={cn(
              'min-w-0 break-words text-prose text-pretty',
              short && 'max-h-[4.5rem] overflow-hidden',
              short && clipped && '[mask-image:linear-gradient(to_bottom,black_60%,transparent)]',
            )}
          >
            <Markdown text={report} />
          </div>
        ) : (
          <p className="text-body text-muted-foreground">No summary.</p>
        )}
        {short && (clipped || list.length > 0) && (
          <Button variant="ghost" size="sm" className="-ml-3 self-start" onClick={() => setExpanded(true)}>
            Show all
          </Button>
        )}
        {list.length > 0 && !short && (
          <ul className="flex flex-col gap-2">
            {list.map((item, i) => (
              <li key={i} className="min-w-0 text-body">
                {named(item) ? (
                  <div className="flex flex-wrap items-center gap-2">
                    <span className="machine break-all" translate="no">{item.name}</span>
                    {typeof item.status === 'string' && <StatusChip status={item.status} />}
                    {typeof item.dropped === 'string' && (
                      <span className="text-meta text-muted-foreground">{item.dropped}</span>
                    )}
                    <Fold summary={<span className="text-meta text-muted-foreground">raw</span>}>
                      {() => <JsonBlock value={item} />}
                    </Fold>
                  </div>
                ) : (
                  <Fold summary={<span className="machine text-meta">attachment {i + 1}</span>}>
                    {() => <JsonBlock value={item} />}
                  </Fold>
                )}
              </li>
            ))}
          </ul>
        )}
      </div>
    </section>
  )
}
