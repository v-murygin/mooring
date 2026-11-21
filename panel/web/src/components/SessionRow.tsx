import { Cloud, ExternalLink, SquareTerminal, type LucideIcon } from 'lucide-react'
import { Link } from 'react-router-dom'

import type { SessionOrigin, SessionRow as Row } from '@/api/sessions'
import { Age } from '@/components/Age'
import { Lamp, type LampMotion } from '@/components/Lamp'
import { modelEffort, projectName, sessionTitle } from '@/components/SessionHeader'
import { StatusChip } from '@/components/StatusChip'
import { statusTone, toneRail } from '@/lib/tone'
import { cn } from '@/lib/utils'

const ORIGIN_ICON: Record<SessionOrigin, LucideIcon> = {
  platform: Cloud,
  local: SquareTerminal,
  external: ExternalLink,
}

// What the row's lamp does per state - the same language as StatusChip's
// (spec 5); the chip beside it carries the word.
const LAMP: Record<string, { motion?: LampMotion; hollow?: boolean }> = {
  starting: { motion: 'breathe', hollow: true },
  running: { motion: 'breathe' },
  ended: { hollow: true },
  'unknown - machine offline': { hollow: true },
}

/** The first line of the open question, when the session waits on one. */
function question(row: Row): string | null {
  const text = row.markers[0]?.text
  return text ? text.split('\n')[0].trim() || null : null
}

/** One session in a list: an `<li>` whose ONE link covers the whole row (a
 *  stretched `after:` box), so the row is one target and the link is named by
 *  the title alone.
 *
 *  Every value the old row printed is still in its DOM - project, origin word,
 *  machine, account, model / effort, started, last activity - so nothing that
 *  read a row lost a fact; on a phone `Started` is `sr-only`.
 *
 *  `compact` is the narrow list pane beside a session (lg+): its width is a
 *  column, not the viewport, so the model / account tokens always take their
 *  own line there. */
export function SessionRow({ row, current = false, compact = false }: {
  row: Row
  current?: boolean
  compact?: boolean
}) {
  const asking = row.display_state === 'needs_input'
  const ended = row.display_state === 'ended'
  const tone = statusTone(row.display_state)
  const lamp = LAMP[row.display_state] ?? {}
  const OriginIcon = ORIGIN_ICON[row.origin] ?? Cloud
  const project = projectName(row)
  const ask = asking ? question(row) : null
  // An external row has no model of its own: no "- / -" token for it.
  const hasModel = row.model !== null || row.effort !== null
  // Tokens and the tile are well-filled; on the current row, which is the
  // well, they flip to the surface so they stay visible.
  const inset = current ? 'bg-surface' : 'bg-well'

  return (
    <li
      className={cn(
        'relative rounded-lg border border-border hover:border-border-strong',
        current ? 'bg-well' : 'bg-surface',
        // The signal rail is the one mark a waiting row carries; no tint, or a
        // list with three waiting rows turns magenta.
        asking && toneRail.blocked,
      )}
    >
      <div className="flex min-w-0 gap-3 px-4 py-3">
        <span
          aria-hidden="true"
          className={cn(
            'relative flex size-9 shrink-0 items-center justify-center rounded-lg text-lead font-semibold uppercase text-muted-foreground',
            inset,
          )}
        >
          {project.slice(0, 1)}
          <span className="absolute -bottom-1 -right-1 flex rounded-full bg-surface p-0.5">
            <Lamp tone={tone} size="md" motion={lamp.motion} hollow={lamp.hollow} />
          </span>
        </span>

        <div className="flex min-w-0 flex-1 flex-col gap-0.5">
          <div className="flex min-w-0 items-baseline gap-2">
            <Link
              to={`/sessions/${row.id}`}
              aria-current={current ? 'page' : undefined}
              className={cn(
                'min-w-0 flex-1 truncate text-lead font-semibold outline-none',
                'after:absolute after:inset-0 after:z-[1] after:rounded-lg focus-visible:after:ring-2 focus-visible:after:ring-ring focus-visible:after:ring-offset-2 focus-visible:after:ring-offset-background',
                ended ? 'text-muted-foreground' : 'text-foreground',
              )}
            >
              {sessionTitle(row)}
            </Link>
            <span className="shrink-0 text-caption">
              <span className="sr-only">Last activity </span>
              <Age iso={row.last_activity_at} />
            </span>
          </div>

          {ask && <p className="truncate text-meta text-st-blocked">{ask}</p>}

          {/* One wrapping line, ordered by CSS so the DOM has each value once:
              phone - where (origin, project, machine) + chip, then the model
              and account tokens on their own line; md+ full width - all on
              one line, chip last; the narrow pane - where on its own line,
              then tokens + chip. */}
          <div className="flex min-w-0 flex-wrap items-center gap-x-2 gap-y-1 text-meta text-muted-foreground">
            <span className={cn('order-1 flex min-w-0 items-center gap-2', compact ? 'basis-full' : 'flex-1 md:flex-none')}>
              <span className="inline-flex shrink-0 items-center">
                <OriginIcon aria-hidden="true" strokeWidth={1.75} className="size-3.5" />
                <span className="sr-only">{row.origin}</span>
              </span>
              <span className="min-w-0 truncate">{project}</span>
              <span className="min-w-0 shrink-[2] truncate">{row.machine_name}</span>
            </span>
            {(hasModel || row.account !== null) && (
              <span className={cn('order-3 flex min-w-0 gap-1.5', !compact && 'basis-full md:basis-auto')}>
                {hasModel && <span className={cn('truncate rounded-sm px-1.5', inset)}>{modelEffort(row)}</span>}
                {row.account !== null && <span className={cn('num shrink-0 rounded-sm px-1.5', inset)}>#{row.account}</span>}
              </span>
            )}
            <span className={cn('order-3 sr-only', !compact && 'md:not-sr-only')}>
              Started <Age iso={row.created_at} />
            </span>
            <span className={cn('ml-auto shrink-0', compact ? 'order-4' : 'order-2 md:order-4')}>
              <StatusChip status={row.display_state} />
            </span>
          </div>
        </div>
      </div>
    </li>
  )
}
