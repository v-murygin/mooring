import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog'
import { modKeyName, SHORTCUTS, setHelpOpen, useHelpOpen } from '@/lib/shortcuts'

/** Every keyboard shortcut, opened by `?` (spec P7). The single keys work
 *  outside a field and a terminal; Cmd/Ctrl+K works everywhere. */
export function ShortcutsSheet() {
  const open = useHelpOpen()
  const mod = modKeyName()
  return (
    <Dialog open={open} onOpenChange={setHelpOpen}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>Keyboard shortcuts</DialogTitle>
          <DialogDescription>
            The single keys work when you are not typing in a field or the terminal.
          </DialogDescription>
        </DialogHeader>
        <dl className="flex flex-col gap-2">
          {SHORTCUTS.map((s) => (
            <div key={s.id} className="flex items-center justify-between gap-4">
              <dt className="text-body">{s.label}</dt>
              <dd className="flex shrink-0 items-center gap-1">
                {s.keys.map((k) => (
                  <kbd key={k} className="machine min-w-6 rounded-sm border border-border bg-well px-1.5 py-0.5 text-center text-meta">
                    {k === 'mod' ? mod : k}
                  </kbd>
                ))}
              </dd>
            </div>
          ))}
        </dl>
      </DialogContent>
    </Dialog>
  )
}
