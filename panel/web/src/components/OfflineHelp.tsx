import { RotateCw, Play } from 'lucide-react'
import { useState } from 'react'

import { watchdogCommand, watchdogStatus, type Machine } from '@/api/machines'
import { Confirm } from '@/components/Confirm'
import { CopyLine } from '@/components/CopyLine'
import { Button } from '@/components/ui/button'
import { Sheet, SheetContent, SheetDescription, SheetHeader, SheetTitle } from '@/components/ui/sheet'
import { Well } from '@/components/Surface'
import { ACTION_STEP, offlineHelp, watchdogConfirmText, type WatchdogStatus } from '@/lib/offlineHelp'
import { toneText } from '@/lib/tone'
import { cn } from '@/lib/utils'
import { usePoll } from '@/usePoll'

/** The help itself: the title, the numbered steps with their commands, and
 *  the watchdog's Restart / Start behind its Confirm. The watchdog is read
 *  only for a machine that has one. */
function Body({ machine, sheet }: { machine: Machine; sheet: boolean }) {
  const { data } = usePoll(
    () => (machine.has_watchdog ? (watchdogStatus(machine.id) as Promise<WatchdogStatus>) : Promise.resolve(null)),
    [machine.id, machine.has_watchdog],
  )
  const help = offlineHelp(machine, data ?? null)
  const [confirming, setConfirming] = useState(false)
  const [outcome, setOutcome] = useState<string | null>(null)
  const [failed, setFailed] = useState<string | null>(null)

  async function send(command: 'restart' | 'start') {
    setConfirming(false)
    setOutcome(null)
    setFailed(null)
    try {
      await watchdogCommand(machine.id, command)
      setOutcome(command === 'start' ? 'Start requested' : 'Restart requested')
    } catch (err) {
      setFailed(err instanceof Error ? err.message : 'The request failed')
    }
  }

  const Icon = help.action === 'start' ? Play : RotateCw
  return (
    <div className="flex flex-col gap-3">
      {!sheet && <p className="text-body font-medium">{help.title}</p>}
      <ol className="flex list-decimal flex-col gap-2.5 pl-5 text-body marker:text-muted-foreground">
        {help.steps.map((step, i) => (
          <li key={i} className="min-w-0 pl-1">
            <div className="flex flex-col gap-1.5">
              <span className="text-pretty">{step.text}</span>
              {step.commands?.map((c) => <CopyLine key={c} value={c} label="command" block />)}
              {help.action && i === ACTION_STEP && (
                <div>
                  <Button type="button" size="sm" variant="soft" onClick={() => setConfirming(true)}>
                    <Icon aria-hidden="true" strokeWidth={1.75} />
                    {help.action === 'start' ? 'Start' : 'Restart the agent'}
                  </Button>
                </div>
              )}
            </div>
          </li>
        ))}
      </ol>
      {outcome && <p role="status" className="text-body text-muted-foreground">{outcome}</p>}
      {failed && <p role="alert" className={cn('text-body', toneText.bad)}>{failed}</p>}
      {confirming && help.action && (
        <Confirm
          {...watchdogConfirmText(help.action, machine.name)}
          onConfirm={() => void send(help.action!)}
          onCancel={() => setConfirming(false)}
        />
      )}
    </div>
  )
}

/** What to check when a Mac is offline, with the exact commands (spec P12):
 *  `inline` in a page (New session, the machine's detail), `sheet` from the
 *  dock's "Mac offline" line, where it draws its own "What to check" trigger
 *  and reads the watchdog only once opened. */
export function OfflineHelp({ machine, variant }: { machine: Machine; variant: 'inline' | 'sheet' }) {
  const [open, setOpen] = useState(false)
  if (variant === 'inline') {
    return (
      <Well tone="warn" className="px-3 py-2.5">
        <Body machine={machine} sheet={false} />
      </Well>
    )
  }
  return (
    <>
      <Button type="button" size="sm" variant="quiet" onClick={() => setOpen(true)}>What to check</Button>
      <Sheet open={open} onOpenChange={setOpen}>
        <SheetContent>
          <SheetHeader>
            <SheetTitle>{offlineHelp(machine, null).title}</SheetTitle>
            <SheetDescription>What to check, in order.</SheetDescription>
          </SheetHeader>
          {open && <Body machine={machine} sheet />}
        </SheetContent>
      </Sheet>
    </>
  )
}
