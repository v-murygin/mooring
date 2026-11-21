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

/** The state pill: a /15 tint in the tone with the text in the tone. The tint
 *  is the chip's whole shell - no outline - so it is measured as text on its
 *  own tint: >= 4.62:1 light and >= 4.85:1 dark over `--ground` and over
 *  `--surface` (DESIGN.md 2.2).
 *
 *  `idle` is NOT an idle-tinted pill: a grey tint on every calm chip is a page
 *  of grey lozenges. It is the well fill with the idle text, which reads as "a
 *  label", not as a state. The text stays `text-st-idle` rather than
 *  `text-muted-foreground` (the same grey to within two lightness points) so
 *  every chip's colour still comes from its tone - 4.84:1 light, 5.86:1 dark on
 *  the well.
 *
 *  Over `--raised` in dark the /15 tint is thinner than its measurement: `bad`
 *  measures 4.32:1 there. A pill on a floating layer (dock, sheet) in a status
 *  tone sits on a `--surface` element inside it, or is the attention card's
 *  `/10` (4.94:1). */
export const toneChip: Record<Tone, string> = {
  idle: 'bg-well text-st-idle',
  running: 'bg-st-running/15 text-st-running',
  blocked: 'bg-st-blocked/15 text-st-blocked',
  good: 'bg-st-good/15 text-st-good',
  bad: 'bg-st-bad/15 text-st-bad',
  warn: 'bg-st-warn/15 text-st-warn',
}

/** THE LAMP's fill - a solid dot in the tone. A session's state at a glance;
 *  `blocked` (signal magenta) lights only when it waits on you. */
export const toneFill: Record<Tone, string> = {
  idle: 'bg-st-idle',
  running: 'bg-st-running',
  blocked: 'bg-st-blocked',
  good: 'bg-st-good',
  bad: 'bg-st-bad',
  warn: 'bg-st-warn',
}

/** The lamp's halo, drawn behind the dot and animated (or not) by `Lamp`.
 *  Decoration beside a word, so it owes no contrast of its own. */
export const toneHalo: Record<Tone, string> = {
  idle: 'bg-st-idle/35',
  running: 'bg-st-running/35',
  blocked: 'bg-st-blocked/35',
  good: 'bg-st-good/35',
  bad: 'bg-st-bad/35',
  warn: 'bg-st-warn/35',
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
