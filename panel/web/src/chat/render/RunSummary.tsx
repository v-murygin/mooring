// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/tools/views/TaskView.tsx (MIT)
import { useContext } from 'react'
import { Check, CircleAlert } from 'lucide-react'

import { Button } from '@/components/ui/button'
import { toneText } from '@/lib/tone'
import { cn } from '@/lib/utils'

import type { ChatItem, Status } from '../items'
import { RunContext, stepsOf, type Step } from '../runs'
import { toolLabel } from './ToolIcon'

/** How many of a run's latest steps show under its row (Happy's TaskView). */
const SHOWN_STEPS = 3

/** A step's status at the right of its line: the turning ring while it runs (a
 *  still dot when motion is reduced), a tick when done, the alert icon on an
 *  error; the word is for a screen reader. */
function StepStatus({ status }: { status: Status | undefined }) {
  if (status === 'running') {
    return (
      <span className={cn('flex size-4 shrink-0 items-center justify-center', toneText.running)}>
        <span aria-hidden="true" className="size-3 animate-spin rounded-full border-2 border-current border-t-transparent motion-reduce:hidden" />
        <span aria-hidden="true" className="hidden size-2 rounded-full bg-current motion-reduce:block" />
        <span className="sr-only">running</span>
      </span>
    )
  }
  if (status === undefined) return null
  if (status === 'cancelled') return <span className="shrink-0 text-meta">cancelled</span>
  const Icon = status === 'error' ? CircleAlert : Check
  return (
    <span className={cn('flex shrink-0 items-center', status === 'error' ? toneText.bad : toneText.good)}>
      <Icon aria-hidden="true" strokeWidth={1.75} className="size-4" />
      <span className="sr-only">{status}</span>
    </span>
  )
}

/** A step's name and what it worked on. */
function stepLine(step: Step): { name: string; full: string; title: string } {
  if (step.kind === 'tool') return { name: toolLabel(step), full: step.name, title: step.title }
  const name = step.agent_type || 'Subagent'
  return { name, full: name, title: step.title ?? '' }
}

/** Under a subagent's row: its last three steps, each with its status, "+N more steps" for
 *  the rest, and "Show full run", which opens the whole run in the chat's run sheet. The
 *  row never draws the run itself. Indented to the row's text column. */
export function RunSummary({ runId, items }: { runId: string; items: ChatItem[] }) {
  const openRun = useContext(RunContext)
  const steps = stepsOf(items)
  const shown = steps.slice(-SHOWN_STEPS)
  const more = steps.length - shown.length
  return (
    <div data-slot="run-summary" className="flex min-w-0 flex-col pb-1 pl-[2.375rem] pr-2">
      {shown.length > 0 && (
        <ul className="flex min-w-0 flex-col">
          {shown.map((step) => {
            const line = stepLine(step)
            return (
              <li key={step.id} className="flex min-h-6 min-w-0 items-center gap-2 text-meta text-muted-foreground">
                <span translate="no" className="min-w-0 flex-1 truncate">
                  <span title={line.full} className="font-medium">{line.name}</span>
                  {line.title !== '' && <> {line.title}</>}
                </span>
                <StepStatus status={step.status} />
              </li>
            )
          })}
        </ul>
      )}
      {(more > 0 || openRun) && (
        <div className="flex min-w-0 flex-wrap items-center gap-x-2">
          {more > 0 && (
            <span className="num text-meta text-muted-foreground">
              +{more} more {more === 1 ? 'step' : 'steps'}
            </span>
          )}
          {openRun && (
            <Button
              type="button"
              variant="ghost"
              size="sm"
              onClick={() => openRun(runId)}
              className={cn('coarse:min-h-11', more === 0 && '-ml-3')}
            >
              Show full run
            </Button>
          )}
        </div>
      )}
    </div>
  )
}
