// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/MessageView.tsx (MIT)
import { cn } from '@/lib/utils'

/** A label between turns, as Happy draws an agent event: centred muted text,
 *  no rules - a turn's duration, a compaction, a local command, a notice from
 *  Claude Code. A slash command is the command itself, so it is set in mono. */
export function Divider({ label }: { label: string }) {
  const command = label.startsWith('/')
  return (
    <div role="separator" aria-label={label} className="flex justify-center px-2 text-body text-muted-foreground">
      <span
        className={cn('min-w-0 max-w-full break-words text-center', command && 'font-mono')}
        translate={command ? 'no' : undefined}
      >
        {label}
      </span>
    </div>
  )
}
