import { Button } from '@/components/ui/button'

/** The keys an on-screen keyboard has no way to send.
 *
 *  A bare xterm.js on a phone can type text and cannot send an arrow, an Esc or
 *  a Ctrl chord - which are most of what an agent prompt asks for. This is the
 *  whole of B4's point: intervening from a phone.
 *
 *  Presentational on purpose. It owns no socket and knows nothing about the
 *  claim: `Terminal` renders it only while it holds the keyboard and hands it
 *  one callback, so the claim gate stays implemented exactly once.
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
]

export function TerminalKeys({ onKey }: { onKey: (bytes: string) => void }) {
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
          onClick={() => onKey(key.bytes)}
        >
          {key.label}
        </Button>
      ))}
    </div>
  )
}
