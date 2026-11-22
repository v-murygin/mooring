import { hasOpenTodos, useLiveFacts } from '@/chat/derive'
import { ContextGauge } from '@/components/composer/ContextGauge'
import { TodoBar } from '@/components/composer/TodoBar'
import { cn } from '@/lib/utils'

/** Above the dock's status row: the todo bar (spec P3), and the context
 *  gauge when `gauge` - there is no composer action row to carry it, because
 *  this tab is not the writer or the session is external (the writer's gauge
 *  sits in ComposerChips). It renders outside a composer too (the external
 *  session's dock area), so it reads only `useLiveFacts()`, never
 *  `useComposer()` - and so the window is the live model's alone. Nothing at
 *  all when neither has anything to show, so the dock keeps no empty gap. */
export function ComposerAbove({ gauge }: { gauge: boolean }) {
  const { todos, contextTokens, model } = useLiveFacts()
  const bar = hasOpenTodos(todos)
  const ring = gauge && contextTokens !== null
  if (!bar && !ring) return null
  return (
    <div className="flex min-w-0 items-start gap-2">
      {bar && <div className="min-w-0 flex-1"><TodoBar todos={todos} /></div>}
      {ring && (
        // Beside the bar it sits on the bar's centre line; alone, it takes no more than its own height.
        <div className={cn('ml-auto flex items-center', bar && 'min-h-9 coarse:min-h-11')}>
          <ContextGauge tokens={contextTokens} liveModel={model} rowModel={null} />
        </div>
      )}
    </div>
  )
}
