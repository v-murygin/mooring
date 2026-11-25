import { Check, Copy, GitFork } from 'lucide-react'
import { useEffect, useRef, useState } from 'react'
import type * as React from 'react'

import { copyText } from '@/lib/clipboard'
import { toneText } from '@/lib/tone'
import { cn } from '@/lib/utils'

/** How long a finger must rest to ask for the copy action, how far it may
 *  drift, and how long the action stays up unused. */
const HOLD_MS = 500
const DRIFT_PX = 10
const ARMED_MS = 5000

/** A message, or a command, with a Copy action, and for an owner's prompt
 *  that a fork can start from a "Fork from here" key beside it. With a mouse
 *  the keys show on hover or keyboard focus. On a touch screen they are not
 *  there until the text is held for half a second, which opens them (and they
 *  go again after a few seconds or once used). A refused clipboard is said,
 *  and never looks like a copy. */
export function CopyMessage({ text, what, className, onFork, children }: {
  text: string
  /** "message" or "command": the key's name is "Copy <what>". */
  what: string
  className?: string
  /** Draws "Fork from here" and runs on its press. */
  onFork?: () => void
  children: React.ReactNode
}) {
  const [armed, setArmed] = useState(false)
  const [state, setState] = useState<'ready' | 'copied' | 'refused'>('ready')
  const hold = useRef<number | undefined>(undefined)
  const from = useRef<{ x: number; y: number } | null>(null)
  const away = useRef<number | undefined>(undefined)
  useEffect(() => () => { window.clearTimeout(hold.current); window.clearTimeout(away.current) }, [])

  useEffect(() => {
    if (!armed) return
    away.current = window.setTimeout(() => setArmed(false), ARMED_MS)
    return () => window.clearTimeout(away.current)
  }, [armed])
  useEffect(() => {
    if (state !== 'copied') return
    const id = window.setTimeout(() => setState('ready'), 1500)
    return () => window.clearTimeout(id)
  }, [state])

  const cancel = () => { window.clearTimeout(hold.current); from.current = null }

  async function copy() {
    if (await copyText(text)) {
      setState('copied')
      setArmed(false)
    } else {
      setState('refused')
    }
  }

  const Icon = state === 'copied' ? Check : Copy
  const key = cn(
    'inline-flex size-7 items-center justify-center rounded-full border border-border bg-raised text-muted-foreground shadow-float',
    'hover:text-foreground focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring coarse:size-11',
  )
  // A hidden key takes no press, so the text under it can still be selected.
  const shown = (always: boolean) => always
    ? 'visible pointer-events-auto'
    : 'pointer-events-none opacity-0 focus-visible:pointer-events-auto focus-visible:opacity-100 group-hover/copy:pointer-events-auto group-hover/copy:opacity-100'
  return (
    <div
      className={cn('group/copy relative min-w-0', className)}
      onPointerDown={(e) => {
        if (e.pointerType === 'mouse') return
        from.current = { x: e.clientX, y: e.clientY }
        hold.current = window.setTimeout(() => setArmed(true), HOLD_MS)
      }}
      onPointerMove={(e) => {
        const start = from.current
        if (start && Math.hypot(e.clientX - start.x, e.clientY - start.y) > DRIFT_PX) cancel()
      }}
      onPointerUp={cancel}
      onPointerCancel={cancel}
    >
      <div className={cn('min-w-0 coarse:pr-0', onFork ? 'pr-[4.25rem]' : 'pr-9')}>{children}</div>
      <div className="pointer-events-none absolute right-1 top-1 flex gap-1 coarse:gap-2">
        {onFork && (
          <button
            type="button"
            data-armed={armed ? 'true' : undefined}
            aria-label="Fork from here"
            onClick={() => {
              setArmed(false)
              onFork()
            }}
            className={cn(key, shown(armed))}
          >
            <GitFork aria-hidden="true" strokeWidth={1.75} className="size-4" />
          </button>
        )}
        <button
          type="button"
          data-armed={armed ? 'true' : undefined}
          aria-label={state === 'copied' ? 'Copied' : `Copy ${what}`}
          onClick={copy}
          className={cn(key, shown(armed || state !== 'ready'))}
        >
          <Icon aria-hidden="true" strokeWidth={1.75} className="size-4" />
        </button>
      </div>
      {state === 'refused' && (
        <span role="alert" className={cn('block text-meta', toneText.warn)}>Not copied - the browser refused</span>
      )}
    </div>
  )
}
