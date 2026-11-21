/** The one status scale. Six roles, chosen by WHAT THE READER MUST DO and never
 *  by the mood of the word, and this file is the only place a status colour
 *  class is written down - so two screens can never paint the same state in two
 *  colours. */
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
 *  on top of `bg-well`: tone text on its `/15` tint over the well fill
 *  measures 3.90-4.26:1 in light. `Well` handles this by dropping `bg-well`
 *  when it is toned - see Surface.tsx. Over `--surface` the same pair is
 *  4.59-5.00:1 light but 3.90 (running) / 4.23 (bad) dark, so the words on a
 *  tint are `--foreground` and the tone stays on the rail and the icon
 *  (DESIGN.md 2.3). */
export const toneTint: Record<Tone, string> = {
  idle: '',
  running: 'bg-st-running/15',
  blocked: 'bg-st-blocked/15',
  good: 'bg-st-good/15',
  bad: 'bg-st-bad/15',
  warn: 'bg-st-warn/15',
}

/** A solid fill in the tone - a bar or a block, such as the usage meter's
 *  warn and bad fills. */
export const toneFill: Record<Tone, string> = {
  idle: 'bg-st-idle',
  running: 'bg-st-running',
  blocked: 'bg-st-blocked',
  good: 'bg-st-good',
  bad: 'bg-st-bad',
  warn: 'bg-st-warn',
}

/** THE LAMP's dot (Happy's StatusDot). In light, `running`, `blocked` and
 *  `good` take their brighter `-dot` colours: the text colours are dark enough
 *  for 4.5:1 and read as near-black at 6-12px, while a dot needs only 3:1
 *  (>= 3.20:1 light, the blocked dot on `--card`). `idle`, `bad` and `warn`
 *  have no separate dot colour. `blocked` (orange) lights only when a session
 *  waits on you. */
export const toneDot: Record<Tone, string> = {
  idle: 'bg-st-idle',
  running: 'bg-st-running-dot',
  blocked: 'bg-st-blocked-dot',
  good: 'bg-st-good-dot',
  bad: 'bg-st-bad',
  warn: 'bg-st-warn',
}

/** The one word-to-tone map: a session state, the display state core reports
 *  for a silent machine, and a report's or a command's outcome. One function,
 *  so every screen that shows the same word paints it the same (DESIGN.md 2.4).
 *
 *  An unrecognised word falls to `idle` - the neutral tone - and every caller
 *  renders the word itself beside it, so a state this map has never heard of
 *  still reads. */
export function statusTone(status: string | null | undefined): Tone {
  switch (status) {
    case 'starting': case 'running': return 'running'
    case 'needs_input': return 'blocked'
    case 'unknown - machine offline': return 'warn'
    case 'done': return 'good'
    case 'failed': return 'bad'
    default: return 'idle'
  }
}

/** The word a state chip prints. Two raw values read badly as words -
 *  `needs_input` and core's `unknown - machine offline` - and are shortened;
 *  everything else, a word this file has never heard of included, prints
 *  verbatim. The raw value stays on the element (`data-state`), so nothing that
 *  reads the state loses it. */
export function statusLabel(status: string): string {
  switch (status) {
    case 'needs_input': return 'needs input'
    case 'unknown - machine offline': return 'machine offline'
    default: return status
  }
}
