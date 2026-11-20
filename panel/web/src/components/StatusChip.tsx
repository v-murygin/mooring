import { StateChip } from '@/components/StateChip'
import { statusTone } from '@/lib/tone'

// The eight-glyph vocabulary, copied verbatim from the bot's telegram.py
// `STATUS_EMOJI`: glyph AND word, because the chat surface prints both
// deliberately.
//
// ⚪ is ALSO "cron is off" in EnabledMark, and 🟢 is "cron is on" there while
// Board draws it for a free lane. On the Automation screen a schedule row and a
// round's status chip land a few pixels apart, so those two readings sit on one
// page. The clash is inherited rather than introduced: telegram.py declares
// SLOT_FREE_EMOJI, SCHEDULE_ON_EMOJI and SCHEDULE_OFF_EMOJI immediately under
// this map and gets away with it because two chat replies are never on screen
// together. A page is.
//
// It is still not resolved HERE, and not out of deference to the copy. Half of
// it cannot be: 🟢 is not in this map at all, so a swap on this side would move
// one glyph of a two-glyph clash. And this map is the queue's legend rather
// than the panel's to renumber - a `queued` drawn white in Telegram and
// something else in the browser is two vocabularies for one status. The
// schedule and lane glyphs are the decoration side, aria-hidden over a word
// that already says on / off / free, which is the side that gives.
const GLYPH: Record<string, string> = {
  queued: '⚪', prepared: '🟡', approved: '🔵', in_progress: '⚙️',
  paused_quota: '⏸️', done: '✅', failed: '❌', skipped: '⏭️',
}

/** A task's status, in the chip every state word in the panel uses.
 *
 *  The glyph stays and the colour is new. All eight statuses used to render in
 *  one grey with the whole state signal offloaded onto the emoji, so `failed`
 *  and `done` were typographically identical - and an emoji is the one part of a
 *  page a reader can be blind to, or have rendered as a box. */
export function StatusChip({ status }: { status: string }) {
  return <StateChip label={status} tone={statusTone(status)} glyph={GLYPH[status] ?? '❔'} />
}
