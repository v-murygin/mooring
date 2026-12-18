import { useState } from 'react'

import { handoffSession, type HandoffResult, type SessionRow } from '@/api/sessions'
import { Notice } from '@/components/Notice'
import { sessionTitle } from '@/components/SessionHeader'
import { Button } from '@/components/ui/button'
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog'
import type { SessionSocket } from '@/lib/sessionSocket'
import { errorText } from '@/lib/utils'

/** Continue on the Mac: the session ends here and its conversation opens again in a
 *  terminal on its Mac (`mooring continue`). Idle, one button sends it at once. In a turn
 *  (`running` or `needs_input`) there are two: "After this turn" waits for the turn to end,
 *  "Interrupt and continue" sends the socket's own interrupt first and posts the handoff
 *  once the interrupt is acked - core never interrupts. A refusal, core's text or the
 *  interrupt's reason, is said in the dialog and nothing is posted after a refused
 *  interrupt. `onSent` gets core's answer and closes the dialog. */
export function HandoffDialog({ session, socket, onCancel, onSent }: {
  session: SessionRow
  socket: SessionSocket | null
  onCancel: () => void
  onSent: (result: HandoffResult) => void
}) {
  const inTurn = session.state === 'running' || session.state === 'needs_input'
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)

  async function send(interrupt: boolean) {
    if (busy) return
    setBusy(true)
    setRefusal(null)
    try {
      if (interrupt) {
        const ack = await socket?.interrupt()
        if (!ack?.ok) {
          setRefusal(`The turn was not interrupted${ack?.reason ? ` (${ack.reason})` : ''}`)
          setBusy(false)
          return
        }
      }
      onSent(await handoffSession(session.id))
    } catch (err) {
      setRefusal(errorText(err, 'core did not answer'))
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open) onCancel() }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Continue on the Mac</DialogTitle>
          <DialogDescription>
            {`Ends ${sessionTitle(session)} here and opens the same conversation in a terminal on ${session.machine_name}: run \`mooring continue ${session.id}\` there.`}
            {inTurn && ' It is in a turn now.'}
          </DialogDescription>
        </DialogHeader>
        {refusal && <Notice>{refusal}</Notice>}
        <DialogFooter>
          <Button variant="ghost" type="button" onClick={onCancel}>Cancel</Button>
          {inTurn ? (
            <>
              <Button variant="outline" type="button" disabled={busy} onClick={() => void send(false)}>
                After this turn
              </Button>
              <Button type="button" disabled={busy || !socket} onClick={() => void send(true)}>
                Interrupt and continue
              </Button>
            </>
          ) : (
            <Button type="button" disabled={busy} onClick={() => void send(false)}>
              Continue on the Mac
            </Button>
          )}
        </DialogFooter>
      </DialogContent>
    </Dialog>
  )
}
