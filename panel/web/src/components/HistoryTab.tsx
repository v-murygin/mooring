import { useEffect, useState } from 'react'
import { useNavigate } from 'react-router-dom'

import { ApiError, fetchJson } from '@/api/client'
import { Age } from '@/components/Age'
import { Item } from '@/components/ItemGroup'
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
 *  Asked for once when it mounts, never polled: each ask makes the Mac read the
 *  tail of its newest transcripts - so the machine screen mounts it only when
 *  the owner asks to see past conversations.
 *
 *  It renders ROWS (`li`), for the `ItemGroup` the caller puts it in; the
 *  loading, failure and empty states are a row each. */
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

  if (state.phase === 'loading') {
    return <li className="px-4 py-3"><Loading level="block" what="Asking the machine" /></li>
  }
  if (state.phase === 'failed') {
    return (
      <li className="flex flex-col items-start gap-2 px-4 py-3">
        <Notice tone="warn">{state.message}</Notice>
        <Button size="sm" variant="quiet" onClick={() => setAttempt((n) => n + 1)}>Try again</Button>
      </li>
    )
  }
  if (state.items.length === 0) {
    return <li className="px-4 py-3 text-body text-muted-foreground">No conversations yet</li>
  }

  const resume = (item: HistoryItem & { cwd: string }) => navigate(
    `/new?machine=${machineId}&cwd=${encodeURIComponent(item.cwd)}`
    + `&resume_from=${encodeURIComponent(item.claude_session_id)}`,
  )
  return (
    <>
      {state.items.map((item) => {
        const cwd = item.cwd
        return (
          <Item
            key={item.claude_session_id}
            title={item.title ?? <span className="text-muted-foreground">Untitled</span>}
            subtitle={(
              <>
                {cwd
                  ? <span translate="no" className="machine break-words">{cwd}</span>
                  : <span>No folder recorded</span>}
                {' · '}
                <Age iso={item.last_at} />
              </>
            )}
            right={cwd && (
              <Button size="sm" variant="quiet" aria-label={`Continue ${item.title ?? 'Untitled'}`}
                onClick={() => resume({ ...item, cwd })}>
                Continue
              </Button>
            )}
          />
        )
      })}
    </>
  )
}
