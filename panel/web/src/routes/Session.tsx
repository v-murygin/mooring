import { useEffect, useState } from 'react'
import { useParams } from 'react-router-dom'

import { listMachines } from '@/api/machines'
import { getSession } from '@/api/sessions'
import { Banner } from '@/components/Banner'
import { ChatView } from '@/components/ChatView'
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

type Tab = 'chat' | 'terminal'
const TAB_KEY = 'wm.session.tab'
const PHONE = '(max-width: 767px)'

function readTab(): Tab | null {
  try {
    const stored = localStorage.getItem(TAB_KEY)
    return stored === 'chat' || stored === 'terminal' ? stored : null
  } catch {
    return null
  }
}

function writeTab(tab: Tab): void {
  try {
    localStorage.setItem(TAB_KEY, tab)
  } catch { /* storage blocked: the choice is not remembered */ }
}

/** The viewer's last choice, else Chat on a phone - a terminal at 375px is a
 *  keyhole - and Terminal on a desktop. */
function firstTab(): Tab {
  return readTab() ?? (window.matchMedia(PHONE).matches ? 'chat' : 'terminal')
}

/** One session (spec 11.2): the header, the Chat and Terminal tabs and the
 *  control strip for a session in platform tmux, then the report and the
 *  timeline.
 *
 *  ONE socket per screen, opened once the origin is known: it always carries
 *  the chat, and `terminal` is asked for only where a pane exists (platform
 *  and local), and the relay accepts keys only from a viewer that asked for it
 *  - so the strip, below both tabs, works on either. An external session has
 *  no pane to type into: Chat only and no strip, and the chat says why. Both
 *  tabs stay mounted: xterm attaches to its container on mount, and the chat
 *  keeps every line it was sent. */
export function Session() {
  const { id = '' } = useParams()
  const sessionId = Number(id)
  const detail = usePoll(() => getSession(sessionId), [sessionId])
  const machines = usePoll(listMachines)
  const { refresh } = detail
  const [tab, setTab] = useState<Tab>(firstTab)
  const [chatTitle, setChatTitle] = useState<string | null>(null)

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
    const opened = openSessionSocket(id, { terminal, chat: true })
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
  // The transcript's own title stands in for a session that has none.
  const shown = session.title || !chatTitle ? data : { ...data, session: { ...session, title: chatTitle } }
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
        <SessionHeader detail={shown} machine={machine} onChanged={changed} />
        {socket && (
          <>
            <Tabs
              value={live ? tab : 'chat'}
              onValueChange={(value) => {
                const next: Tab = value === 'terminal' ? 'terminal' : 'chat'
                setTab(next)
                writeTab(next)
              }}
            >
              <TabsList>
                <TabsTrigger value="chat">Chat</TabsTrigger>
                {live && <TabsTrigger value="terminal">Terminal</TabsTrigger>}
              </TabsList>
              {/* forceMount on both: xterm attaches to its container on mount,
                  and the chat's stream lives in its view, so neither is
                  unmounted by a tab switch. */}
              <TabsContent value="chat" forceMount className="data-[state=inactive]:hidden">
                <ChatView socket={socket} origin={session.origin} onTitle={setChatTitle} />
              </TabsContent>
              {live && (
                <TabsContent value="terminal" forceMount className="data-[state=inactive]:hidden">
                  <Terminal socket={socket} />
                </TabsContent>
              )}
            </Tabs>
            {live && <ControlStrip socket={socket} detail={data} onAnswered={changed} />}
          </>
        )}
        <ReportView session={session} />
        <Timeline events={data.events} />
      </div>
    </PageShell>
  )
}
