import { Pencil } from 'lucide-react'
import { useEffect, useId, useRef, useState, type FormEvent } from 'react'

import { renameMachine } from '@/api/machines'
import { Button } from '@/components/ui/button'
import { Input } from '@/components/ui/input'
import { errorText } from '@/lib/utils'

/** The machine's name as the screen's heading, with Rename beside it. Rename swaps the
 *  heading for the inline form: Enter saves, Esc cancels, Save waits for a trimmed name that
 *  is not empty and not the current one. core's refusal reads under the field. Focus goes
 *  back to Rename after either way out, since the control that was pressed is gone. */
export function MachineName({ machine, onRenamed }: {
  machine: { id: number; name: string }
  onRenamed: () => void
}) {
  const [editing, setEditing] = useState(false)
  const [name, setName] = useState(machine.name)
  const [busy, setBusy] = useState(false)
  const [refusal, setRefusal] = useState<string | null>(null)
  const renameButton = useRef<HTMLButtonElement>(null)
  const returnFocus = useRef(false)
  const errorId = useId()

  useEffect(() => {
    if (!editing && returnFocus.current) {
      returnFocus.current = false
      renameButton.current?.focus()
    }
  }, [editing])

  const trimmed = name.trim()
  const changed = trimmed !== '' && trimmed !== machine.name

  function close() {
    returnFocus.current = true
    setEditing(false)
    setRefusal(null)
  }

  async function submit(e: FormEvent) {
    e.preventDefault()
    if (!changed || busy) return
    setBusy(true)
    setRefusal(null)
    try {
      await renameMachine(machine.id, trimmed)
      onRenamed()
      close()
    } catch (err) {
      setRefusal(errorText(err, 'The machine was not renamed'))
    } finally {
      setBusy(false)
    }
  }

  if (!editing) {
    return (
      <div className="flex min-w-0 items-center gap-2 px-4">
        <h2 className="min-w-0 truncate text-lead" translate="no">{machine.name}</h2>
        <Button ref={renameButton} variant="ghost" size="sm"
          onClick={() => { setName(machine.name); setEditing(true) }}>
          <Pencil aria-hidden="true" strokeWidth={1.75} />
          Rename
        </Button>
      </div>
    )
  }

  return (
    <form className="flex flex-col gap-1.5 px-4" onSubmit={submit}>
      <div className="flex flex-wrap items-center gap-2">
        <Input aria-label="Machine name" className="machine w-48 max-w-full flex-1" value={name}
          autoComplete="off" autoCapitalize="off" spellCheck={false} autoFocus
          aria-invalid={refusal ? true : undefined}
          aria-describedby={refusal ? errorId : undefined}
          onChange={(e) => setName(e.target.value)}
          onKeyDown={(e) => { if (e.key === 'Escape') close() }} />
        <Button type="submit" size="sm" disabled={!changed || busy}>Save</Button>
        <Button type="button" variant="ghost" size="sm" onClick={close}>Cancel</Button>
      </div>
      {refusal && <p id={errorId} role="alert" className="text-meta text-destructive">{refusal}</p>}
    </form>
  )
}
