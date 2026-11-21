import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { ApiError, fetchJson } from '@/api/client'
import { Age } from '@/components/Age'
import { EmptyState } from '@/components/EmptyState'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { Button } from '@/components/ui/button'

/** One past conversation as the machine's agent reads it from its transcripts.
 *  Any field but the id can be null: a transcript with no title, or no cwd yet. */
interface HistoryItem {
  claude_session_id: string
  cwd: string | null
  title: string | null
  last_at: string | null
}

type State =
  | { phase: 'loading' }
  | { phase: 'ready'; items: HistoryItem[] }
  | { phase: 'failed'; message: string }

function failure(err: unknown): string {
  if (err instanceof ApiError && err.status === 503) return 'Machine offline'
  if (err instanceof ApiError && err.status === 504) return 'Machine did not answer - try again'
  return err instanceof Error && err.message ? err.message : 'The panel did not answer'
}

/** A machine's past Claude Code conversations, newest first, each one a way to
 *  carry on: Continue opens New session pinned to that machine and folder,
 *  resuming that conversation.
 *
 *  Asked for once when the tab opens, never polled: each ask makes the Mac
 *  read the tail of its newest transcripts. */
export function HistoryTab({ machineId }: { machineId: number }) {
  const navigate = useNavigate()
  const [state, setState] = useState<State>({ phase: 'loading' })
  const [attempt, setAttempt] = useState(0)

  useEffect(() => {
    let live = true
    setState({ phase: 'loading' })
    fetchJson<{ items: HistoryItem[] }>(`/machines/${machineId}/history`).then(
      (body) => { if (live) setState({ phase: 'ready', items: body.items }) },
      (err: unknown) => { if (live) setState({ phase: 'failed', message: failure(err) }) },
    )
    return () => { live = false }
  }, [machineId, attempt])

  if (state.phase === 'loading') return <Loading level="block" what="Asking the machine" />
  if (state.phase === 'failed') {
    return (
      <div className="flex flex-col items-start gap-2">
        <Notice tone="warn">{state.message}</Notice>
        <Button size="sm" variant="outline" onClick={() => setAttempt((n) => n + 1)}>Try again</Button>
      </div>
    )
  }
  if (state.items.length === 0) return <EmptyState>No conversations yet</EmptyState>

  const resume = (item: HistoryItem & { cwd: string }) => navigate(
    `/new?machine=${machineId}&cwd=${encodeURIComponent(item.cwd)}`
    + `&resume_from=${encodeURIComponent(item.claude_session_id)}`,
  )
  return (
    <ul className="divide-y divide-border rounded-md border border-border">
      {state.items.map((item) => {
        const cwd = item.cwd
        return (
          <li key={item.claude_session_id}
            className="flex flex-wrap items-center justify-between gap-x-3 gap-y-2 px-3 py-3">
            <div className="flex min-w-0 flex-1 flex-col gap-1">
              <p className="break-words text-body font-medium">
                {item.title ?? <span className="text-muted-foreground">Untitled</span>}
              </p>
              <p className="flex flex-wrap items-baseline gap-x-3 text-meta">
                {cwd
                  ? <span className="machine min-w-0 break-words text-muted-foreground">{cwd}</span>
                  : <span className="text-muted-foreground">No folder recorded</span>}
                <Age iso={item.last_at} />
              </p>
            </div>
            {cwd && (
              <Button size="sm" variant="soft" aria-label={`Continue ${item.title ?? 'Untitled'}`}
                onClick={() => resume({ ...item, cwd })}>
                Continue
              </Button>
            )}
          </li>
        )
      })}
    </ul>
  )
}
