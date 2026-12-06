import { useCallback, useState, type ReactNode } from 'react'
import { useNavigate, useParams } from 'react-router-dom'

import { listMachines } from '@/api/machines'
import { MachineShell } from '@/components/MachineShell'
import { Notice } from '@/components/Notice'
import { AppBar } from '@/components/PageShell'
import { ShellKeys } from '@/components/ShellKeys'
import { Button } from '@/components/ui/button'
import type { ShellSocket, ShellState } from '@/lib/shellSocket'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { usePoll } from '@/usePoll'

type Shown = { tone: 'warn' | 'idle'; text: ReactNode; again: boolean }

/** What the owner is told for each reason the shell closed. `closed` is the owner's own
 *  Close and `disabled` is a Mac's setting: neither is cured by opening again. */
function notice(reason: string, mac: string): Shown {
  switch (reason) {
    case 'taken':
      return { tone: 'idle', text: 'Opened in another tab.', again: true }
    case 'idle':
      return { tone: 'idle', text: 'Closed after 15 minutes without typing.', again: true }
    case 'exited':
      return { tone: 'idle', text: 'The shell exited.', again: true }
    case 'offline':
      return { tone: 'warn', text: `${mac} is offline or the connection dropped.`, again: true }
    case 'timeout':
      return { tone: 'warn', text: `${mac} did not answer. Update its agent.`, again: true }
    case 'closed':
      return { tone: 'idle', text: 'Closed.', again: false }
    case 'failed':
      return { tone: 'warn', text: `tmux refused to start the shell on ${mac}.`, again: true }
    case 'disabled':
      return {
        tone: 'warn',
        text: <>The shell is turned off on {mac}: <code className="machine">machine_shell = false</code> in its config.toml.</>,
        again: false,
      }
    default:
      return { tone: 'warn', text: 'The shell connection failed.', again: true }
  }
}

/** What the owner is told when the panel refuses a frame: it was not sent, the shell goes on. */
function refused(reason: string): string {
  return reason === 'too_long' ? 'Input too long - not sent.' : 'Input not sent.'
}

/** `/machines/<id>/shell`: one Mac's shell in the browser. The terminal opens on mount and
 *  detaches on leaving, which gives the Mac's shell its grace; Close ends it now. A closed
 *  shell stays on screen with the reason; Open again is a new mount, so a new socket. */
export function Shell() {
  const { id } = useParams()
  const machineId = Number(id)
  const navigate = useNavigate()
  const { data } = usePoll(listMachines)
  const name = data?.find((m) => m.id === machineId)?.name
  const mac = name ?? 'this Mac'
  const touch = useMediaQuery('(pointer: coarse)')

  const [attempt, setAttempt] = useState(0)
  const [socket, setSocket] = useState<ShellSocket | null>(null)
  const [state, setState] = useState<ShellState>({ phase: 'connecting' })
  const onSocket = useCallback((next: ShellSocket) => setSocket(next), [])
  const onState = useCallback((next: ShellState) => setState(next), [])
  const [refusal, setRefusal] = useState<string | null>(null)
  const onError = useCallback((reason: string) => setRefusal(reason), [])

  const machineHref = `/machines?machine=${machineId}`
  const shown = state.phase === 'closed' ? notice(state.reason, mac) : null

  function close() {
    socket?.close()
    navigate(machineHref)
  }

  function again() {
    setState({ phase: 'connecting' })
    setRefusal(null)
    setAttempt((n) => n + 1)
  }

  return (
    <div className="grid h-dvh min-w-0 grid-cols-[minmax(0,1fr)] grid-rows-[auto_auto_minmax(0,1fr)_auto]">
      <AppBar
        back={{ to: machineHref, label: 'Machine' }}
        title={name ? `Shell · ${name}` : 'Shell'}
        actions={<Button variant="outline" size="sm" onClick={close}>Close</Button>}
      />
      <p className="px-4 pt-3 text-meta text-muted-foreground md:px-6">
        {`Runs as you on ${mac}. Closes 5 minutes after you leave this page, or after 15 minutes without typing.`}
      </p>
      <div className="flex min-h-0 flex-col gap-3 px-4 py-3 md:px-6">
        {shown && (
          <div className="flex flex-wrap items-center gap-3">
            <div className="min-w-0 flex-1"><Notice tone={shown.tone}>{shown.text}</Notice></div>
            {shown.again && <Button variant="outline" onClick={again}>Open again</Button>}
          </div>
        )}
        {refusal && <Notice tone="warn">{refused(refusal)}</Notice>}
        <MachineShell key={attempt} machineId={machineId} onSocket={onSocket} onState={onState} onError={onError} />
      </div>
      {touch && (
        <div className="px-3 pb-[max(env(safe-area-inset-bottom),0.75rem)]">
          <ShellKeys onKey={(bytes) => socket?.send(bytes)} disabled={state.phase !== 'open'} />
        </div>
      )}
    </div>
  )
}
