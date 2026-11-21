import { StateChip } from '@/components/StateChip'
import { statusTone } from '@/lib/tone'

// The session states, the display state for a silent machine, and a report's
// outcome. Glyph AND word: a glyph is aria-hidden decoration over the word, and one
// glyph must not carry two readings on one page - ⚪ and 🟢 are also
// EnabledMark's off / on.
const GLYPH: Record<string, string> = {
  starting: '⏳', running: '⚙️', needs_input: '✋', idle: '💤', ended: '⏹️',
  'unknown - machine offline': '📴', done: '✅', failed: '❌',
}

/** A status word, in the chip every state word in the panel uses.
 *
 *  The glyph and the colour both stay. In one grey with the whole state signal
 *  offloaded onto the emoji, `needs_input` and `idle` are typographically identical -
 *  and an emoji is the one part of a page a reader can be blind to, or have
 *  rendered as a box. */
export function StatusChip({ status }: { status: string }) {
  return <StateChip label={status} tone={statusTone(status)} glyph={GLYPH[status] ?? '❔'} />
}
