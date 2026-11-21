import { cn } from '@/lib/utils'

/** A short rule either side of a label between turns: a turn's duration, a
 *  compaction, a local command, a notice from Claude Code. A slash command is
 *  the command itself, so it is set in mono. */
export function Divider({ label }: { label: string }) {
  const command = label.startsWith('/')
  return (
    <div role="separator" aria-label={label} className="flex items-center justify-center gap-2 text-caption text-muted-foreground">
      <span aria-hidden="true" className="h-px w-6 shrink-0 bg-border" />
      <span
        className={cn('min-w-0 max-w-[80%] break-words text-center', command && 'font-mono')}
        translate={command ? 'no' : undefined}
      >
        {label}
      </span>
      <span aria-hidden="true" className="h-px w-6 shrink-0 bg-border" />
    </div>
  )
}
