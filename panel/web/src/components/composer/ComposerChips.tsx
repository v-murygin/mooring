import { useLiveFacts } from '@/chat/derive'
import { ContextGauge } from '@/components/composer/ContextGauge'
import { useComposer } from '@/components/composer/ComposerContext'
import { ModeModelChips } from '@/components/composer/ModeModelChips'

/** The composer action row's left (the writer's): the live mode and model
 *  chips (spec P2), then the context gauge (spec P3). */
export function ComposerChips() {
  const { session } = useComposer()
  const live = useLiveFacts()
  return (
    <div className="flex min-w-0 items-center gap-1">
      <ModeModelChips />
      <ContextGauge tokens={live.contextTokens} liveModel={live.model} rowModel={session.model} />
    </div>
  )
}
