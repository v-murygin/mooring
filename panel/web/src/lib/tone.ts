/** The one status scale. Six roles, chosen by WHAT THE READER MUST DO and never
 *  by the mood of the word, and this file is the only place a status colour
 *  class is written down. Five app files each picked their own rose / amber /
 *  sky / violet before this, and two of them already disagreed about the same
 *  obligation state. */
export type Tone = 'idle' | 'running' | 'blocked' | 'good' | 'bad' | 'warn'

/** Text in a status colour. */
export const toneText: Record<Tone, string> = {
  idle: 'text-st-idle',
  running: 'text-st-running',
  blocked: 'text-st-blocked',
  good: 'text-st-good',
  bad: 'text-st-bad',
  warn: 'text-st-warn',
}

/** THE SIGNATURE. A 3px gutter down the left edge of anything carrying state.
 *  `idle` draws NOTHING - not a grey rail, not the plain border. A grey rail on
 *  every calm card is a 2px edge against 1px on the other three sides: an
 *  asymmetry with no meaning, and a page where nothing looks urgent because
 *  everything looks slightly wonky. A rail on every row is a rail on nothing.
 *  The coloured rail is the ONLY vertical accent in the panel, and at 3px it
 *  reads as an edge of the object rather than a stripe drawn near it. */
export const toneRail: Record<Tone, string> = {
  idle: 'border-l-0',
  running: 'border-l-[3px] border-l-st-running',
  blocked: 'border-l-[3px] border-l-st-blocked',
  good: 'border-l-[3px] border-l-st-good',
  bad: 'border-l-[3px] border-l-st-bad',
  warn: 'border-l-[3px] border-l-st-warn',
}

/** A tint, for a block whose whole subject is the state. Never on its own - a
 *  tint always has a rail, a chip or a word with it.
 *
 *  `/15`, not `/12`: Tailwind's opacity scale is 0-100 in steps of five and
 *  `bg-st-bad/12` emits no rule at all, so `blocked`, `bad` and `warn` - the
 *  three roles that mean "waiting on you", "it failed" and "degraded" - would
 *  have rendered with no tint while `running` and `good` at `/10` rendered with
 *  one. Exactly backwards, and silent.
 *
 *  A tint is composited over what is BEHIND it, so the caller must not put one
 *  on top of `bg-well`: tone text on a tint over the well fill measures
 *  3.7-4.1:1 in light. `Well` handles this by dropping `bg-well` when it is
 *  toned - see Surface.tsx. */
export const toneTint: Record<Tone, string> = {
  idle: '',
  running: 'bg-st-running/15',
  blocked: 'bg-st-blocked/15',
  good: 'bg-st-good/15',
  bad: 'bg-st-bad/15',
  warn: 'bg-st-warn/15',
}

/** Outline chip: border in the tone, text in the tone.
 *
 *  `/70`, not `/50`. A chip outline is a non-text visual indicator and WCAG
 *  1.4.11 wants 3:1 against what surrounds it. At /50 the outlines measured
 *  2.0-2.4:1 in light - a border that looks like a printing error rather than a
 *  border. /70 is the first step where every tone clears 3:1 on both `--surface`
 *  and `--well`, in both themes. `idle` uses the full-strength `--st-idle` for
 *  the same reason: `border-border-strong` cannot reach 3:1 at any alpha
 *  without changing the token. */
export const toneChip: Record<Tone, string> = {
  idle: 'border-st-idle/70 text-st-idle',
  running: 'border-st-running/70 text-st-running',
  blocked: 'border-st-blocked/70 text-st-blocked',
  good: 'border-st-good/70 text-st-good',
  bad: 'border-st-bad/70 text-st-bad',
  warn: 'border-st-warn/70 text-st-warn',
}

/** The one shared vocabulary map. Run.tsx and Evidence.tsx both read obligation
 *  states and they used to disagree about `overridden` - amber on one screen,
 *  sky on the other, for the same obligation. One function, both screens.
 *
 *  `open` is `running` in both vocabularies: an obligation that is open is a
 *  check the machine still owes, and a dispatch that is open is one it is still
 *  running. That is what makes one switch correct for two vocabularies.
 *
 *  An unrecognised state falls to `idle` - the neutral tone - and every caller
 *  renders the state's own name beside it, so a state this map has never heard
 *  of still reads. */
export function stateTone(state: string | null | undefined): Tone {
  switch (state) {
    case 'passed': case 'reported': return 'good'
    case 'failed': return 'bad'
    case 'unverified': return 'warn'
    case 'overridden': return 'blocked'
    case 'open': return 'running'
    case 'superseded': return 'idle'
    default: return 'idle'
  }
}

/** Task status -> tone. The eight of transitions.py plus the unknown.
 *  `queued`, `prepared` and `skipped` are `idle`: nothing is happening to them
 *  and nothing is wrong with them. */
export function statusTone(status: string): Tone {
  switch (status) {
    case 'approved': case 'in_progress': return 'running'
    case 'paused_quota': return 'warn'
    case 'done': return 'good'
    case 'failed': return 'bad'
    default: return 'idle'
  }
}
