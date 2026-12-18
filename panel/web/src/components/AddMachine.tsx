import { Plus } from 'lucide-react'
import { useEffect, useState, type FormEvent } from 'react'

import { addMachine, getConfig } from '@/api/machines'
import { CopyLine } from '@/components/CopyLine'
import { Field } from '@/components/Field'
import { Notice } from '@/components/Notice'
import { Button } from '@/components/ui/button'
import {
  Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle, DialogTrigger,
} from '@/components/ui/dialog'
import { Input } from '@/components/ui/input'
import { isMacDesktop, pairLink } from '@/lib/pairLink'

type Created = { code: string; expires_at: string }

/** Lives only while the dialog is open: closing unmounts it, and the code with
 *  it. Core shows the code once, so nothing here is kept for a later look. */
function AddMachineForm({ onAdded }: { onAdded: () => void }) {
  const [name, setName] = useState('')
  const [busy, setBusy] = useState(false)
  const [error, setError] = useState<string | null>(null)
  const [created, setCreated] = useState<Created | null>(null)
  const [installCommand, setInstallCommand] = useState<string | null>(null)

  useEffect(() => {
    let current = true
    getConfig().then(
      (config) => { if (current) setInstallCommand(config.install_command) },
      () => {},
    )
    return () => { current = false }
  }, [])

  async function submit(e: FormEvent) {
    e.preventDefault()
    setBusy(true)
    setError(null)
    try {
      const result = await addMachine(name.trim())
      setCreated({ code: result.code, expires_at: result.expires_at })
      onAdded()
    } catch (err) {
      setError(err instanceof Error ? err.message : 'Could not add the machine')
    } finally {
      setBusy(false)
    }
  }

  if (created) {
    return (
      <div className="flex flex-col gap-3">
        <p className="text-body">
          Pairing code{' '}
          <span className="machine rounded-sm bg-well px-1.5 py-0.5 font-semibold">{created.code}</span>, valid until{' '}
          <time dateTime={created.expires_at} className="machine">
            {new Date(created.expires_at).toLocaleString()}
          </time>. It is not shown again.
        </p>
        {isMacDesktop() && (
          <div className="flex flex-col gap-1.5">
            <Button asChild variant="pill" className="self-start">
              <a href={pairLink(window.location.origin, created.code)} aria-describedby="open-in-app-hint">Open in Mooring</a>
            </Button>
            <p id="open-in-app-hint" className="text-meta text-muted-foreground">
              Opens the Mac app with the code filled in. Needs the app on this Mac.
            </p>
          </div>
        )}
        <p className="text-meta text-muted-foreground">Run these on the new Mac, in order.</p>
        <div className="flex flex-col gap-2">
          {/* The panel's WM_AGENT_INSTALL is a uv requirement (a pinned tag of the
              repo), quoted: zsh would read its `#subdirectory` as a glob. */}
          <CopyLine value={installCommand ? `uv tool install '${installCommand}'` : null} label="install command" block />
          <CopyLine value={`mooring pair ${created.code} --server ${window.location.origin}`} label="pair command" block />
          <CopyLine value="mooring install --watchdog" label="watchdog command" block />
        </div>
      </div>
    )
  }

  return (
    <form onSubmit={submit} className="flex flex-col gap-3">
      <Field label="Name" htmlFor="machine-name">
        <Input id="machine-name" value={name} autoComplete="off" autoCapitalize="off"
          spellCheck={false} onChange={(e) => setName(e.target.value)} />
      </Field>
      {error && <Notice>{error}</Notice>}
      <Button type="submit" disabled={busy || !name.trim()}>Create code</Button>
    </form>
  )
}

/** The Add machine dialog and its trigger. `compact` is the header's `+` icon
 *  button (its name "Add machine" in an `sr-only` span); the default is the ink
 *  pill with the words, for the empty state. */
export function AddMachine({ onAdded, compact = false }: { onAdded: () => void; compact?: boolean }) {
  const [open, setOpen] = useState(false)
  return (
    <Dialog open={open} onOpenChange={setOpen}>
      <DialogTrigger asChild>
        {compact ? (
          <Button variant="ghost" size="icon">
            <Plus aria-hidden="true" strokeWidth={1.75} className="!size-5" />
            <span className="sr-only">Add machine</span>
          </Button>
        ) : (
          <Button variant="pill">
            <Plus aria-hidden="true" strokeWidth={1.75} />
            Add machine
          </Button>
        )}
      </DialogTrigger>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Add machine</DialogTitle>
          <DialogDescription>Name the Mac, then pair it with the code.</DialogDescription>
        </DialogHeader>
        {open && <AddMachineForm onAdded={onAdded} />}
      </DialogContent>
    </Dialog>
  )
}
