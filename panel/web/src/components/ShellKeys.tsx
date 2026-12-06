import { Button } from '@/components/ui/button'

/** The keys an on-screen keyboard has no way to send: arrows, Esc, Tab, Enter and the two
 *  Ctrl chords a shell needs. Presentational: the page renders it on a touch screen and hands
 *  it one callback into `ShellSocket.send`. */
const KEYS: ReadonlyArray<{ label: string; name: string; bytes: string }> = [
  // Names are what the accessible label says and what a test selects on; labels are what a
  // thumb sees. They differ for the arrows because a screen reader reading "←" says nothing
  // useful.
  { label: '←', name: 'Left', bytes: '\x1b[D' },
  { label: '→', name: 'Right', bytes: '\x1b[C' },
  { label: '↑', name: 'Up', bytes: '\x1b[A' },
  { label: '↓', name: 'Down', bytes: '\x1b[B' },
  { label: 'Esc', name: 'Esc', bytes: '\x1b' },
  { label: 'Tab', name: 'Tab', bytes: '\t' },
  { label: 'Enter', name: 'Enter', bytes: '\r' },
  { label: 'Ctrl-C', name: 'Ctrl-C', bytes: '\x03' },
  { label: 'Ctrl-D', name: 'Ctrl-D', bytes: '\x04' },
]

export function ShellKeys({ onKey, disabled }: {
  onKey: (bytes: string) => void
  disabled?: boolean
}) {
  return (
    // One row that scrolls sideways inside its own box, so the keys cost one line of a phone
    // screen rather than three. The row scrolls and the page never does; the negative margin
    // runs it to the page's edges, so a key cut at the edge says there is more, and the
    // padding puts the first and last key back on the content line. Each key is a `--well`
    // pill, 44px tall under a finger.
    <div className="-mx-3 flex gap-1.5 overflow-x-auto overscroll-x-contain px-3 scrollbar-none">
      {KEYS.map((key) => (
        <Button
          key={key.name}
          size="sm"
          variant="soft"
          aria-label={key.name}
          className="min-w-8 shrink-0 rounded-full px-3 font-mono font-normal coarse:min-w-11"
          disabled={disabled}
          onClick={() => onKey(key.bytes)}
        >
          {key.label}
        </Button>
      ))}
    </div>
  )
}
