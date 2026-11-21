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
    // Wraps rather than scrolls: a horizontally scrolling row on a phone hides
    // half its own buttons, and the page must never scroll sideways.
    <div className="flex flex-wrap gap-1">
      {KEYS.map((key) => (
        <Button
          key={key.name}
          size="sm"
          variant="outline"
          aria-label={key.name}
          className="min-w-10 font-mono text-eyebrow"
          disabled={disabled}
          onClick={() => onKey(key.bytes)}
        >
          {key.label}
        </Button>
      ))}
    </div>
  )
}
