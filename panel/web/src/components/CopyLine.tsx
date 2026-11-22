import { Check, Copy } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'

import { Button } from '@/components/ui/button'
import { copyText } from '@/lib/clipboard'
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
export function CopyLine({ value, label, block = false }: {
  value: string | null
  label?: string
  /** A full-width mono well (a command to paste); the default is an inline value. */
  block?: boolean
}) {
  const [state, setState] = useState<'ready' | 'copied' | 'refused'>('ready')
  // The revert has to be cancellable: these render inside a polling list, so a
  // row can unmount between the copy and the 1.5s that puts the word back.
  const revert = useRef<number | undefined>(undefined)
  useEffect(() => () => window.clearTimeout(revert.current), [])

  if (!value) return <span className="text-muted-foreground">-</span>

  // The only reason to make these copyable is to paste into a shell, and a
  // newline in a pasted line submits it, and a folder name or a session title
  // is text someone else chose.
  const oneLine = value.trim()
  const safe = !oneLine.includes('\n') && !oneLine.includes('\r')

  async function copy() {
    if (await copyText(oneLine)) {
      setState('copied')
      revert.current = window.setTimeout(() => setState('ready'), 1500)
    } else {
      setState('refused')
    }
  }

  return (
    <span className={cn('flex flex-wrap items-center gap-2', block ? 'w-full' : 'inline-flex max-w-full')}>
      <span
        className={cn(
          'machine min-w-0 break-all text-meta',
          block ? 'flex-1 rounded-md bg-well px-2.5 py-2' : 'rounded-sm bg-well px-1.5 py-0.5',
        )}
      >
        {oneLine}
      </span>
      {safe ? (
        <Button
          variant="soft"
          size="sm"
          className="shrink-0"
          // The state is in the name as well as in the word, so the answer
          // reaches a reader who is not looking at the button they just pressed.
          aria-label={state === 'copied' ? 'copied' : label ? `copy ${label}` : 'copy'}
          onClick={copy}
        >
          {state === 'copied'
            ? <Check aria-hidden="true" strokeWidth={1.75} />
            : <Copy aria-hidden="true" strokeWidth={1.75} />}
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
        // "the text" and not "the path": the callers pass a folder path, an id
        // and an install command, so only the neutral noun is true everywhere.
        <span role="alert" className={cn('text-meta', toneText.warn)}>
          Could not copy - the browser refused. Select the text and copy it by hand.
        </span>
      )}
    </span>
  )
}
