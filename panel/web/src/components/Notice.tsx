import type * as React from 'react'

import { Well } from '@/components/Surface'

/** core's own refusal, read back to the owner. 17 sites said this in six
 *  spellings, rose in three files and amber in two, for one class of message.
 *
 *  `bad` and `warn` are refusals and interrupt with `role="alert"`; `idle` is a
 *  confirmation ("hold asked for") and is announced politely instead, because
 *  nothing went wrong and nothing is waiting on the reader.
 *
 *  `whitespace-pre-wrap` because core writes multi-line refusals and they are
 *  rendered verbatim - never paraphrased, never re-derived here - and
 *  `break-words` because a refusal names a worktree path often enough. */
export function Notice({ tone = 'bad', children }: {
  tone?: 'bad' | 'warn' | 'idle'
  children: React.ReactNode
}) {
  const live = tone === 'idle'
  return (
    <Well tone={tone}>
      <p
        role={live ? 'status' : 'alert'}
        aria-live={live ? 'polite' : undefined}
        className="whitespace-pre-wrap break-words text-body"
      >
        {children}
      </p>
    </Well>
  )
}
