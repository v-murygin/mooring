import { Button } from '@/components/ui/button'

/** The keys an on-screen keyboard has no way to send.
 *
 *  A bare xterm.js on a phone can type text and cannot send an arrow, an Esc or
 *  a Ctrl chord - which are most of what an agent prompt asks for, and a digit
 *  answers a numbered dialog menu at once. This is what intervening from a
 *  phone takes.
 *
 *  Presentational on purpose. It owns no socket and knows nothing about the
 *  claim: `Terminal` and `ControlStrip` render it only while they hold the
 *  keyboard and hand it one callback into `SessionSocket.sendKeys`, so the
 *  claim gate stays implemented exactly once.
 */
const KEYS: ReadonlyArray<{ label: string; name: string; bytes: string }> = [
  // Names are what the accessible label says and what a test selects on; labels
  // are what a thumb sees. They differ for the arrows because a screen reader
  // reading "←" says nothing useful.
  { label: '←', name: 'Left', bytes: '\x1b[D' },
  { label: '→', name: 'Right', bytes: '\x1b[C' },
  { label: '↑', name: 'Up', bytes: '\x1b[A' },
  { label: '↓', name: 'Down', bytes: '\x1b[B' },
  { label: 'Esc', name: 'Esc', bytes: '\x1b' },
  { label: 'Tab', name: 'Tab', bytes: '\t' },
  { label: 'Enter', name: 'Enter', bytes: '\r' },
  { label: 'Ctrl-C', name: 'Ctrl-C', bytes: '\x03' },
  { label: 'Ctrl-D', name: 'Ctrl-D', bytes: '\x04' },
  // A digit answers a numbered dialog menu at once (spike row 20).
  { label: '1', name: '1', bytes: '1' },
  { label: '2', name: '2', bytes: '2' },
  { label: '3', name: '3', bytes: '3' },
]

export function TerminalKeys({ onKey, disabled }: {
  onKey: (bytes: string) => void
  disabled?: boolean
}) {
  return (
    // One row that scrolls sideways INSIDE the dock (spec 6.3), so the keys
    // cost one line of a phone screen rather than three. The row scrolls and
    // the page never does: `overflow-x-auto` keeps the overflow in here, and
    // the negative margin lets the row run to the dock's edges, so a key cut
    // at the edge says there is more. The row's own padding puts the first
    // and last key back on the dock's content line. Each key carries a
    // hairline: on the dark dock a well over `--raised` is one shade apart
    // (15% / 16% lightness), so the fill alone draws no key at all.
    <div className="-mx-3 flex gap-1.5 overflow-x-auto overscroll-x-contain px-3 scrollbar-none">
      {KEYS.map((key) => (
        <Button
          key={key.name}
          size="sm"
          variant="soft"
          aria-label={key.name}
          className="h-9 min-w-11 shrink-0 rounded-sm border border-border px-2.5 font-mono text-meta"
          disabled={disabled}
          onClick={() => onKey(key.bytes)}
        >
          {key.label}
        </Button>
      ))}
    </div>
  )
}
