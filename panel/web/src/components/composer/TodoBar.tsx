// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/components/AgentGoalBar.tsx (MIT)

import { useId, useState } from 'react'
import { ChevronDown, Circle, CircleCheck, CircleDot, ListChecks } from 'lucide-react'

import { hasOpenTodos, type Todo } from '@/chat/derive'
import { cn } from '@/lib/utils'

const GLYPH = { completed: CircleCheck, in_progress: CircleDot, pending: Circle } as const
const WORD = { completed: 'done', in_progress: 'doing', pending: 'to do' } as const

/** What the agent is doing now (spec P3, Happy's AgentGoalBar): one row with
 *  "3 of 7" (done of all) and the item in progress - its active form, else
 *  its text; with none in progress, the next to do. Tapping it opens the
 *  whole list, which scrolls inside 40vh. Shown while anything is left to
 *  do; nothing at all once every item is done or there is no list. */
export function TodoBar({ todos }: { todos: Todo[] | null }) {
  const [open, setOpen] = useState(false)
  const listId = useId()
  if (todos === null || !hasOpenTodos(todos)) return null
  const done = todos.filter((t) => t.status === 'completed').length
  const doing = todos.find((t) => t.status === 'in_progress')
  const now = doing ? (doing.activeForm ?? doing.content) : todos.find((t) => t.status === 'pending')?.content
  return (
    <div className="flex min-w-0 flex-col rounded-lg border border-border bg-raised">
      <button
        type="button"
        aria-expanded={open}
        aria-controls={listId}
        onClick={() => setOpen((was) => !was)}
        className="flex min-h-9 min-w-0 items-center gap-2 rounded-lg px-3 text-left text-meta focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring coarse:min-h-11"
      >
        <ListChecks aria-hidden="true" strokeWidth={1.75} className="size-4 shrink-0 text-muted-foreground" />
        <span className="num shrink-0 text-caption text-muted-foreground">
          {done} of {todos.length}<span className="sr-only"> done</span>
        </span>
        {now && <span className="min-w-0 flex-1 truncate">{now}</span>}
        <ChevronDown
          aria-hidden="true"
          strokeWidth={1.75}
          className={cn('ml-auto size-4 shrink-0 text-muted-foreground motion-safe:transition-transform', open && 'rotate-180')}
        />
      </button>
      {open && (
        <ul id={listId} className="flex max-h-[40vh] flex-col gap-1 overflow-y-auto overscroll-contain px-3 pb-2 pt-1">
          {todos.map((t, i) => {
            const Glyph = GLYPH[t.status]
            return (
              <li
                key={i}
                className={cn(
                  'flex min-w-0 items-start gap-2 text-meta',
                  t.status === 'completed' ? 'text-muted-foreground' : 'text-foreground',
                )}
              >
                <Glyph aria-hidden="true" strokeWidth={1.75} className="mt-0.5 size-4 shrink-0" />
                <span className="sr-only">{WORD[t.status]}: </span>
                <span className={cn('min-w-0 break-words', t.status === 'completed' && 'line-through')}>
                  {t.content}
                </span>
              </li>
            )
          })}
        </ul>
      )}
    </div>
  )
}
