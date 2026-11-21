/** A thin rule with a label between turns: a turn's duration, a compaction, a
 *  local command, a notice from Claude Code. */
export function Divider({ label }: { label: string }) {
  return (
    <div role="separator" aria-label={label} className="flex items-center gap-2 text-eyebrow text-muted-foreground">
      <span aria-hidden="true" className="h-px flex-1 bg-border" />
      <span className="min-w-0 max-w-[80%] break-words text-center">{label}</span>
      <span aria-hidden="true" className="h-px flex-1 bg-border" />
    </div>
  )
}
