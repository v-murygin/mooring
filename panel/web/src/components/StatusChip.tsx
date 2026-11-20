import { StateChip } from '@/components/StateChip'
import { statusTone } from '@/lib/tone'

// The eight words and glyphs came with this copied component. They are not
// this platform's session states (`starting`, `running`, `needs_input`,
// `idle`, `ended`), and no screen renders a StatusChip yet.
//
// Glyph AND word: a glyph is aria-hidden decoration over the word, and one
// glyph must not carry two readings on one page - ⚪ and 🟢 are also
// EnabledMark's off / on.
const GLYPH: Record<string, string> = {
  queued: '⚪', prepared: '🟡', approved: '🔵', in_progress: '⚙️',
  paused_quota: '⏸️', done: '✅', failed: '❌', skipped: '⏭️',
}

/** A status word, in the chip every state word in the panel uses.
 *
 *  The glyph and the colour both stay. In one grey with the whole state signal
 *  offloaded onto the emoji, `failed` and `done` are typographically identical -
 *  and an emoji is the one part of a page a reader can be blind to, or have
 *  rendered as a box. */
export function StatusChip({ status }: { status: string }) {
  return <StateChip label={status} tone={statusTone(status)} glyph={GLYPH[status] ?? '❔'} />
}
