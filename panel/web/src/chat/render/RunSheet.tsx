import { useRef } from 'react'
import { measureElement, useVirtualizer } from '@tanstack/react-virtual'

import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'

import { stepsOf, type Run } from '../runs'
import { ConversationItemView } from './ConversationItemView'
import { toolLabel } from './ToolIcon'

/** The run's own list, virtualized like the chat's: a run can be hundreds of steps. */
function RunBody({ run }: { run: Run }) {
  const scroller = useRef<HTMLDivElement>(null)
  const virtualizer = useVirtualizer({
    count: run.children.length,
    getScrollElement: () => scroller.current,
    estimateSize: () => 64,
    getItemKey: (index) => run.children[index].key,
    measureElement,
    overscan: 8,
  })
  const steps = stepsOf(run.children).length
  const facts = [run.agentType, `${steps} ${steps === 1 ? 'step' : 'steps'}`].filter(Boolean).join(' - ')
  return (
    <>
      <SheetHeader>
        <SheetTitle className="break-words">
          <span translate="no">{toolLabel(run.name)}</span>
          {run.label !== '' && <> <span translate="no" className="font-normal text-muted-foreground">{run.label}</span></>}
        </SheetTitle>
        <SheetDescription className="num">{facts}</SheetDescription>
      </SheetHeader>
      <div
        ref={scroller}
        role="region"
        aria-label="Subagent run"
        // A scrolling box a keyboard can reach.
        tabIndex={0}
        className="-mx-6 min-h-0 flex-1 overflow-y-auto overflow-x-hidden overscroll-contain px-6 focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
      >
        <div className="relative w-full" style={{ height: virtualizer.getTotalSize() }}>
          {virtualizer.getVirtualItems().map((row) => (
            <div
              key={row.key}
              data-index={row.index}
              ref={virtualizer.measureElement}
              className="absolute left-0 top-0 w-full min-w-0"
              style={{ transform: `translateY(${row.start}px)` }}
            >
              <ConversationItemView item={run.children[row.index]} />
            </div>
          ))}
        </div>
      </div>
    </>
  )
}

/** One subagent run, whole, in a sheet of its own (Happy opens a tool's detail on its own
 *  screen): a bottom sheet on a phone, a 640px drawer from 768. The chat looks the run up
 *  on every draw, so the sheet follows a run that is still going. A Task call inside it
 *  opens its own run in the same sheet. */
export function RunSheet({ run, onClose }: { run: Run | null; onClose: () => void }) {
  return (
    <Sheet open={run !== null} onOpenChange={(open) => { if (!open) onClose() }}>
      <SheetContent className="h-[85dvh] gap-3 overflow-hidden md:w-[640px]">
        {run && <RunBody key={run.key} run={run} />}
      </SheetContent>
    </Sheet>
  )
}
