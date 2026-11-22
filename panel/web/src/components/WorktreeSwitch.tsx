import { useId } from 'react'

import { cn } from '@/lib/utils'

/** The "New worktree" switch (spec P14), for New session and the fork
 *  dialog: the whole row is the switch, so the target is the row. The agent
 *  makes the worktree under the repo's top level, which the browser does not
 *  know (the folder may be a subfolder), and names the branch after the new
 *  session, whose number is not known yet - so the hint says both in general. */
export function WorktreeSwitch({ checked, onChange, className }: {
  checked: boolean
  onChange: (checked: boolean) => void
  className?: string
}) {
  const labelId = useId()
  const hintId = useId()
  return (
    <button
      type="button"
      role="switch"
      aria-checked={checked}
      aria-labelledby={labelId}
      aria-describedby={hintId}
      onClick={() => onChange(!checked)}
      className={cn(
        'flex min-h-11 w-full min-w-0 items-center gap-3 text-left focus-visible:outline-none coarse:min-h-12',
        className,
      )}
    >
      <span className="flex min-w-0 flex-1 flex-col py-1.5">
        <span id={labelId} className="text-body">New worktree</span>
        <span id={hintId} className="text-meta text-muted-foreground text-pretty">
          A new branch <span className="machine" translate="no">wm/cs-N</span> in the repo&apos;s{' '}
          <span className="machine" translate="no">.claude/worktrees/</span>, from the last commit
        </span>
      </span>
      <span
        aria-hidden="true"
        className={cn(
          'relative h-6 w-10 shrink-0 rounded-full transition-colors duration-150 motion-reduce:transition-none',
          checked ? 'bg-primary' : 'bg-input',
        )}
      >
        <span
          className={cn(
            'absolute left-0.5 top-0.5 size-5 rounded-full bg-background shadow-sm transition-transform duration-150 motion-reduce:transition-none',
            checked && 'translate-x-4',
          )}
        />
      </span>
    </button>
  )
}
