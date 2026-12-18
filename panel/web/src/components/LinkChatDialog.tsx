import { useState, type FormEvent } from 'react'

import { ApiError } from '@/api/client'
import { linkChat } from '@/api/telegram'
import { Field } from '@/components/Field'
import { Notice } from '@/components/Notice'
import { Button } from '@/components/ui/button'
import {
  Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'

const INVALID = 'This code is not valid or has expired - send /start again'
const TOO_MANY = 'Too many tries - wait a few minutes'

/** The code's eight symbols: case, spaces and the dash do not count. */
const symbols = (typed: string) => typed.toUpperCase().replace(/[\s-]/g, '')

function failure(err: unknown): string {
  if (err instanceof ApiError && err.status === 400) return INVALID
  if (err instanceof ApiError && err.status === 429) return TOO_MANY
  return err instanceof ApiError && err.detail ? err.detail : 'Could not link the chat'
}

/** Lives only while the dialog is open, so a closed dialog forgets the code it held. */
function LinkChatForm({ onLinked, onCancel }: { onLinked: () => void; onCancel: () => void }) {
  const [code, setCode] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const typed = symbols(code)

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      await linkChat(`${typed.slice(0, 4)}-${typed.slice(4)}`)
      onLinked()
    } catch (err) {
      setError(failure(err))
      setBusy(false)
    }
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-3">
      <Field label="Code" htmlFor="telegram-link-code">
        <Input id="telegram-link-code" value={code} placeholder="XXXX-XXXX" autoFocus
          autoComplete="off" autoCapitalize="characters" spellCheck={false} className="machine"
          onChange={(e) => setCode(e.target.value)} />
      </Field>
      {error && <Notice>{error}</Notice>}
      <p className="text-meta text-muted-foreground">A linked chat can do everything you can do in Mooring.</p>
      <DialogFooter>
        <Button variant="ghost" type="button" onClick={onCancel}>Cancel</Button>
        <Button type="submit" disabled={busy || typed.length !== 8}>Link</Button>
      </DialogFooter>
    </form>
  )
}

/** Settings > Telegram > Link a chat: the code the bot answered /start with links that chat. */
export function LinkChatDialog({ botName, open, onOpenChange, onLinked }: {
  /** `@mybot`, or words for a bot whose username is not known yet. */
  botName: string
  open: boolean
  onOpenChange: (open: boolean) => void
  onLinked: () => void
}) {
  return (
    <Dialog open={open} onOpenChange={onOpenChange}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Link a chat</DialogTitle>
          <DialogDescription>
            Send /start to {botName} in the chat you want to link. Enter the code the bot answers with.
          </DialogDescription>
        </DialogHeader>
        {open && (
          <LinkChatForm
            onCancel={() => onOpenChange(false)}
            onLinked={() => {
              onOpenChange(false)
              onLinked()
            }}
          />
        )}
      </DialogContent>
    </Dialog>
  )
}
