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
  /** The agent the conversation is of: a resume runs that agent. */
  agent: string | null
  agent_session_id: string
  cwd: string | null
  title: string | null
  last_at: string | null
  /** The Codex home the thread was found in; a resume reopens it there. Left out for Claude. */
  account?: number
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

/** A machine's past Claude Code conversations, newest first; Continue opens New session on
 *  that machine and folder, resuming it, or, for an agent in `offAgents` (turned off on the
 *  Mac), continuing it in another agent with the conversation carried over. Asked once on mount, never polled (each ask makes
 *  the Mac read its transcripts). Renders ROWS for the caller's `ItemGroup`. */
export function HistoryTab({ machineId, offAgents = [] }: { machineId: number; offAgents?: string[] }) {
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

  const resume = (item: HistoryItem & { cwd: string; agent: string }) => {
    const carry = offAgents.includes(item.agent)
    navigate(
      `/new?machine=${machineId}&cwd=${encodeURIComponent(item.cwd)}`
      + (carry
        ? `&carry_agent=${encodeURIComponent(item.agent)}&carry_from=${encodeURIComponent(item.agent_session_id)}`
          + (Number.isInteger(item.account) ? `&carry_account=${item.account}` : '')
        : `&agent=${encodeURIComponent(item.agent)}&resume_from=${encodeURIComponent(item.agent_session_id)}`
          + (Number.isInteger(item.account) ? `&account=${item.account}` : '')),
    )
  }
  return (
    <>
      {state.items.map((item) => {
        const cwd = item.cwd
        // A resume runs the conversation's agent: a row that names none cannot be resumed.
        const agent = typeof item.agent === 'string' ? item.agent : null
        return (
          <Item
            key={item.agent_session_id}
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
            right={cwd && agent !== null && (
              <Button size="sm" variant="quiet" aria-label={`Continue ${item.title ?? 'Untitled'}`}
                onClick={() => resume({ ...item, cwd, agent })}>
                Continue
              </Button>
            )}
          />
        )
      })}
    </>
  )
}
