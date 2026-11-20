import { useEffect, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { cn } from '@/lib/utils'
import { toneText } from '@/lib/tone'

/** A machine value with a copy button beside it.
 *
 *  The accessible name takes the `label`, because a screen that renders a dozen
 *  of these in a column (a machine's paths and ids, say) and says "copy, button"
 *  twelve times over names none of them.
 *
 *  The clipboard promise is awaited. It used to be dropped on the floor, so a
 *  browser that refused the write looked exactly like a browser that made it -
 *  and the owner pasted the previous thing into a shell. A refusal now says so. */
export function CopyLine({ value, label }: {
  value: string | null
  label?: string
}) {
  const [state, setState] = useState<'ready' | 'copied' | 'refused'>('ready')
  // The revert has to be cancellable: these render inside a polling list, so a
  // row can unmount between the copy and the 1.5s that puts the word back.
  const revert = useRef<number | undefined>(undefined)
  useEffect(() => () => window.clearTimeout(revert.current), [])

  if (!value) return <span className="text-subtle">-</span>

  // The only reason to make these copyable is to paste into a shell, and a
  // newline in a pasted line submits it. `branch` is caller-chosen text; the
  // bot already logs it with %r for the same reason.
  const oneLine = value.trim()
  const safe = !oneLine.includes('\n') && !oneLine.includes('\r')

  async function copy() {
    try {
      await navigator.clipboard.writeText(oneLine)
      setState('copied')
      revert.current = window.setTimeout(() => setState('ready'), 1500)
    } catch {
      setState('refused')
    }
  }

  return (
    <span className="inline-flex flex-wrap items-baseline gap-2">
      <span className="machine min-w-0 break-words text-body">{oneLine}</span>
      {safe ? (
        <Button
          variant="link"
          size="sm"
          className="h-auto p-0 text-meta"
          // The state is in the name as well as in the word, so the answer
          // reaches a reader who is not looking at the button they just pressed.
          aria-label={state === 'copied' ? 'copied' : label ? `copy ${label}` : 'copy'}
          onClick={copy}
        >
          {state === 'copied' ? 'Copied' : 'Copy'}
        </Button>
      ) : (
        // Both failure lines end by pointing at the value, because the value is
        // rendered right beside them and is selectable. Naming only what broke
        // would report a dead end this component is standing next to the exit of.
        <span className={cn('text-meta', toneText.warn)}>
          Not copyable - it contains a line break. Select the part you need.
        </span>
      )}
      {state === 'refused' && (
        // An inline span and not a Notice: a Notice draws a Well, which is a
        // div, and this component renders inside table cells and <dd>.
        // "the text" and not "the path": the callers pass a branch, a worktree
        // path and an artifact ref, so only the neutral noun is true everywhere.
        <span role="alert" className={cn('text-meta', toneText.warn)}>
          Could not copy - the browser refused. Select the text and copy it by hand.
        </span>
      )}
    </span>
  )
}
