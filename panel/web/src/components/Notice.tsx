import type * as React from 'react'
import { CircleX, Info, TriangleAlert } from 'lucide-react'

import { Well } from '@/components/Surface'
import { cn } from '@/lib/utils'
import { toneText } from '@/lib/tone'

// The icon beside the words, so bad and warn are told apart by a shape as well
// as by the text - never by the colour alone.
const ICON = { bad: CircleX, warn: TriangleAlert, idle: Info }

/** core's own refusal, read back verbatim. `bad` and `warn` interrupt with `role="alert"`;
 *  `idle` is a confirmation, announced politely. `whitespace-pre-wrap` for multi-line
 *  refusals; the icon sits outside the live element. */
export function Notice({ tone = 'bad', children }: {
  tone?: 'bad' | 'warn' | 'idle'
  children: React.ReactNode
}) {
  const live = tone === 'idle'
  const Icon = ICON[tone]
  return (
    <Well tone={tone} className="flex items-start gap-2.5 px-3 py-2.5">
      <Icon
        aria-hidden="true"
        strokeWidth={1.75}
        className={cn('mt-0.5 size-4 shrink-0', tone === 'idle' ? 'text-muted-foreground' : toneText[tone])}
      />
      <p
        role={live ? 'status' : 'alert'}
        aria-live={live ? 'polite' : undefined}
        className="min-w-0 flex-1 whitespace-pre-wrap break-words text-body"
      >
        {children}
      </p>
    </Well>
  )
}
