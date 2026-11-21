import { Lightbulb } from 'lucide-react'

import { Fold } from './RawJson'

/** The model's thinking, folded shut: it is how the answer was reached, not the
 *  answer. */
export function Thinking({ text }: { text: string }) {
  return (
    <Fold
      summary={
        <span className="flex items-center gap-1 text-meta text-muted-foreground">
          <Lightbulb aria-hidden="true" className="size-3.5" />
          Thinking
        </span>
      }
    >
      {() => (
        <div className="whitespace-pre-wrap break-words border-l-2 border-border pl-3 text-meta text-muted-foreground">
          {text}
        </div>
      )}
    </Fold>
  )
}
