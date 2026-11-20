/** Whether a named switch is on, and what it is called - a machine's automatic
 *  account switch, say.
 *
 *  The glyph is decoration and the word beside it is the fact: a glyph alone has
 *  no text alternative.
 *
 *  That word is `on` / `off` and not `enabled` / `paused` because the control
 *  that touches such a boolean is a button labelled Turn on / Turn off.
 *  A reader who presses Turn off has to hear the row come back saying off - a
 *  second vocabulary for one state reads as a second state.
 *
 *  Neither state gets a rail or a tone. A switch that is on has not passed
 *  anything and one that is off has not failed, so neither is `good` and
 *  neither is `bad` - a page of switches that are on rendering as a page of
 *  green rails is exactly what defeats the signature. */
export function EnabledMark({ enabled, name }: {
  enabled: boolean
  name: string
}) {
  return (
    <span className="inline-flex items-center gap-1">
      <span aria-hidden="true">{enabled ? '🟢' : '⚪'}</span>
      <span className="sr-only">{enabled ? 'on' : 'off'}</span>
      <span className="machine">{name}</span>
    </span>
  )
}
