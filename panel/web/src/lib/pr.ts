import type { PrStatus } from '@/api/sessions'
import type { Tone } from '@/lib/tone'

/** A pull request's status in words, as core's `prs.LABELS` says it. */
export const PR_LABEL: Record<PrStatus, string> = {
  merged: 'Merged',
  closed: 'Closed',
  conflict: 'Conflict',
  checks_failing: 'CI failing',
  changes_requested: 'Changes requested',
  checks_pending: 'CI running',
  approved: 'Approved',
  open: 'Open',
  draft: 'Draft',
}

/** The tone of a status: red where the owner must act, amber for a review that asks for
 *  changes, green when it is through, and no colour for the rest. */
export function prTone(status: PrStatus): Tone {
  if (status === 'checks_failing' || status === 'conflict') return 'bad'
  if (status === 'changes_requested') return 'warn'
  if (status === 'approved' || status === 'merged') return 'good'
  return 'idle'
}
