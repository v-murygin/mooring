import { useId, useState, type FormEvent } from 'react'

import { ApiError } from '@/api/client'
import { approveJoin, type JoinRequest } from '@/api/joins'
import { Field } from '@/components/Field'
import { Button } from '@/components/ui/button'
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { errorText } from '@/lib/utils'

/** Approve a Mac that asked to connect. The name is prefilled with the one it asked for and
 *  can be changed; the code is what the owner compares against the Mac's own screen. A
 *  refusal from core (a name another machine holds, a request that ended) reads under the
 *  field. */
export function ApproveJoinDialog({ request, onApproved, onEnded, onCancel }: {
  request: JoinRequest
  onApproved: () => void
  /** core no longer has the request (it ran out or was decided): nothing left to approve. */
  onEnded: (message: string) => void
  onCancel: () => void
}) {
  const [name, setName] = useState(request.name)
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  const nameId = useId()
  const errorId = useId()

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!name.trim() || busy) return
    setBusy(true)
    setRefusal(null)
    try {
      await approveJoin(request.id, name.trim())
      onApproved()
    } catch (err) {
      const message = errorText(err, 'The request was not approved')
      if (err instanceof ApiError && err.status === 404) return onEnded(message)
      setRefusal(message)
      setBusy(false)
    }
  }

  return (
    <Dialog open onOpenChange={(open) => { if (!open) onCancel() }}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Connect {request.name}?</DialogTitle>
          <DialogDescription>
            Approve only if the Mac shows <span className="machine font-semibold">{request.fingerprint}</span>.
            {' '}The Mac then gets its own token; it is never shown here.
          </DialogDescription>
        </DialogHeader>
        <form onSubmit={submit} className="space-y-4">
          <Field label="Name" htmlFor={nameId}>
            <Input id={nameId} value={name} autoComplete="off" autoCapitalize="off" spellCheck={false}
              autoFocus aria-invalid={refusal ? true : undefined}
              aria-describedby={refusal ? errorId : undefined}
              onChange={(e) => setName(e.target.value)} />
            {refusal && <p id={errorId} role="alert" className="text-meta text-destructive">{refusal}</p>}
          </Field>
          <DialogFooter>
            <Button variant="ghost" type="button" onClick={onCancel}>Cancel</Button>
            <Button type="submit" disabled={busy || !name.trim()}>Approve</Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  )
}
