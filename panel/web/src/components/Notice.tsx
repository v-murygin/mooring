import type * as React from 'react'
import { CircleX, Info, TriangleAlert } from 'lucide-react'

import { Well } from '@/components/Surface'
import { cn } from '@/lib/utils'
import { toneText } from '@/lib/tone'

// The icon beside the words, so bad and warn are told apart by a shape as well
// as by the text - never by the colour alone.
const ICON = { bad: CircleX, warn: TriangleAlert, idle: Info }

/** core's own refusal, read back to the owner. 17 sites said this in six
 *  spellings, rose in three files and amber in two, for one class of message.
 *
 *  `bad` and `warn` are refusals and interrupt with `role="alert"`; `idle` is a
 *  confirmation ("stop asked for") and is announced politely instead, because
 *  nothing went wrong and nothing is waiting on the reader.
 *
 *  `whitespace-pre-wrap` because core writes multi-line refusals and they are
 *  rendered verbatim - never paraphrased, never re-derived here - and
 *  `break-words` because a refusal names a folder path often enough. The icon
 *  sits outside the live element, so what is announced is core's text alone. */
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
