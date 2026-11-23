import { Brain } from 'lucide-react'

import { Fold } from './RawJson'

/** The model's thinking, folded shut: it is how the answer was reached, not the
 *  answer. */
export function Thinking({ id, text }: { id?: string; text: string }) {
  return (
    <Fold id={id} icon={Brain} summary={<span className="text-body text-muted-foreground">Thinking</span>}>
      {() => (
        <div className="whitespace-pre-wrap break-words text-meta italic text-muted-foreground">
          {text}
        </div>
      )}
    </Fold>
  )
}
