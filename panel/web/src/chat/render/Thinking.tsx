import { Brain } from 'lucide-react'

import { Fold } from './RawJson'

/** The model's thinking, folded shut: it is how the answer was reached, not the
 *  answer. */
export function Thinking({ text }: { text: string }) {
  return (
    <Fold icon={Brain} summary={<span className="text-meta text-muted-foreground">Thinking</span>}>
      {() => (
        <div className="whitespace-pre-wrap break-words border-l-2 border-border pl-3 text-meta italic text-muted-foreground">
          {text}
        </div>
      )}
    </Fold>
  )
}
