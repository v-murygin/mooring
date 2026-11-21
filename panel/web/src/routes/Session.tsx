import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'

import { listMachines } from '@/api/machines'
import { getSession } from '@/api/sessions'
import { Banner } from '@/components/Banner'
import { ControlStrip } from '@/components/ControlStrip'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { PageShell } from '@/components/PageShell'
import { ReportView } from '@/components/ReportView'
import { SessionHeader } from '@/components/SessionHeader'
import { Terminal } from '@/components/Terminal'
import { Timeline } from '@/components/Timeline'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { openSessionSocket, type SessionSocket } from '@/lib/sessionSocket'
import { usePoll } from '@/usePoll'

/** A session is watched while it moves: `usePoll`'s own interval is 15 s. */
const DETAIL_INTERVAL_MS = 3000

/** One session (spec 11.2): the header, the Terminal tab and the control strip
 *  for a session in platform tmux, then the report and the timeline.
 *
 *  ONE socket per screen, opened once the origin is known: `terminal` is asked
 *  for only where a pane exists (platform and local), and the relay accepts
 *  keys only from a viewer that asked for it - so the strip works on every tab
 *  of those sessions. An external session has no pane to type into: no
 *  Terminal tab and no strip. */
export function Session() {
  const { id = '' } = useParams()
  const sessionId = Number(id)
  const detail = usePoll(() => getSession(sessionId), [sessionId])
  const machines = usePoll(listMachines)
  const { refresh } = detail

  useEffect(() => {
    const timer = window.setInterval(() => {
      if (document.visibilityState === 'visible') void refresh()
    }, DETAIL_INTERVAL_MS)
    return () => window.clearInterval(timer)
  }, [refresh])

  const origin = detail.data?.session.origin
  const known = origin !== undefined
  const terminal = origin === 'platform' || origin === 'local'
  const [socket, setSocket] = useState<SessionSocket | null>(null)
  useEffect(() => {
    if (!known) return
    const opened = openSessionSocket(id, { terminal, chat: false })
    setSocket(opened)
    return () => {
      opened.close()
      setSocket(null)
    }
  }, [id, known, terminal])

  if (detail.data === null) {
    if (detail.error) {
      return (
        <PageShell>
          <Notice>{detail.error.message || 'core did not answer'}</Notice>
        </PageShell>
      )
    }
    return <Loading />
  }

  const data = detail.data
  const session = data.session
  const machine = machines.data?.find((m) => m.id === session.machine_id) ?? null
  const live = terminal && session.state !== 'ended'
  const changed = () => {
    void refresh()
    void machines.refresh()
  }

  return (
    <PageShell>
      <div className="space-y-6">
        {detail.stale && <Banner kind="stale" />}
        <SessionHeader detail={data} machine={machine} onChanged={changed} />
        {live && socket && (
          <>
            <Tabs defaultValue="terminal">
              <TabsList>
                <TabsTrigger value="terminal">Terminal</TabsTrigger>
              </TabsList>
              {/* forceMount: xterm attaches to its container on mount, so the
                  terminal is never unmounted by a tab switch. */}
              <TabsContent value="terminal" forceMount className="data-[state=inactive]:hidden">
                <Terminal socket={socket} />
              </TabsContent>
            </Tabs>
            <ControlStrip socket={socket} detail={data} onAnswered={changed} />
          </>
        )}
        {session.origin === 'external' && (
          <Notice tone="idle">
            Started outside the platform - read-only. Use <span className="machine">wm run</span> or
            Resume in platform to type here.
          </Notice>
        )}
        <ReportView session={session} />
        <Timeline events={data.events} />
      </div>
    </PageShell>
  )
}
