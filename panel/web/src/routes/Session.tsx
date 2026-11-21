import { useEffect, useId, useState } from 'react'
import { useParams } from 'react-router-dom'

import { listMachines } from '@/api/machines'
import { getSession } from '@/api/sessions'
import { Age } from '@/components/Age'
import { Banner } from '@/components/Banner'
import { ChatView } from '@/components/ChatView'
import { ControlStrip } from '@/components/ControlStrip'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { ReportView } from '@/components/ReportView'
import { SessionHeader } from '@/components/SessionHeader'
import { Terminal } from '@/components/Terminal'
import { Timeline } from '@/components/Timeline'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { openSessionSocket, type SessionSocket } from '@/lib/sessionSocket'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { cn } from '@/lib/utils'
import { SessionsPane, SPLIT } from '@/routes/Sessions'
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

/** One session (spec 11.2, panel spec 6.2). From 1024 the sessions list is
 *  the left pane, with this session's row marked current; the list keeps its
 *  filters while the reader moves between sessions, because only the frame is
 *  keyed by the id. A new id is a new frame - its poll, socket, tab and chat
 *  start clean, as they did when every move went through `/`. */
export function Session() {
  const { id = '' } = useParams()
  const split = useMediaQuery(SPLIT)
  return (
    <div className="lg:grid lg:h-dvh lg:grid-cols-[340px_minmax(0,1fr)] xl:grid-cols-[360px_minmax(0,1fr)]">
      {split && (
        <SessionsPane
          heading="h2"
          currentId={Number(id)}
          className="min-h-0 overflow-y-auto overscroll-contain border-r border-border"
        />
      )}
      <SessionFrame key={id} id={id} />
    </div>
  )
}

/** The frame: an `h-dvh` grid, so the conversation fills what is left and
 *  the dock is the last row - it rides above the iOS keyboard and nothing
 *  scrolls the page. The areas (SessionHeader places its parts in them):
 *
 *    below 1280            from 1280
 *    head                  head  insp
 *    stale                 stale insp
 *    details               main  insp
 *    main  (1fr)           dock  insp
 *    dock
 *
 *  `main` is the tabs and the active tab's body (`minmax(0, 1fr)`, the grid
 *  form of `flex-1 min-h-0`). Both tab panels stay mounted.
 *
 *  ONE socket per screen, opened once the origin is known: it always carries
 *  the chat, and `terminal` is asked for only where a pane exists (platform
 *  and local), and the relay accepts keys only from a viewer that asked for it
 *  - so the strip, below both tabs, works on either. An external session has
 *  no pane to type into: Chat only and no strip, and the chat says why. Both
 *  tabs stay mounted: xterm attaches to its container on mount, and the chat
 *  keeps every line it was sent. An ended session's dock is the ended line,
 *  Resume (SessionHeader's, placed there) and the report's preview. */
function SessionFrame({ id }: { id: string }) {
  const sessionId = Number(id)
  const detail = usePoll(() => getSession(sessionId), [sessionId])
  const machines = usePoll(listMachines)
  const { refresh } = detail
  const [tab, setTab] = useState<Tab>(firstTab)
  const [chatTitle, setChatTitle] = useState<string | null>(null)
  const endedId = useId()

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
        <div className="min-w-0 px-4 pt-safe md:px-6">
          <div className="pt-4"><Notice>{detail.error.message || 'core did not answer'}</Notice></div>
        </div>
      )
    }
    return (
      <div className="flex min-w-0 flex-col gap-3 px-4 pt-safe md:px-6">
        <div className="flex flex-col gap-2 pt-4" aria-hidden="true">
          <Skeleton className="h-7 w-2/3 rounded-md" />
          <Skeleton className="h-6 w-1/3 rounded-full" />
        </div>
        <Loading level="block" />
      </div>
    )
  }

  const data = detail.data
  const session = data.session
  // The transcript's own title stands in for a session that has none.
  const shown = session.title || !chatTitle ? data : { ...data, session: { ...session, title: chatTitle } }
  const machine = machines.data?.find((m) => m.id === session.machine_id) ?? null
  const ended = session.state === 'ended'
  const live = terminal && !ended
  const changed = () => {
    void refresh()
    void machines.refresh()
  }
  // The dock: below 768 it sticks to the bottom edge over a blurred raised
  // fill; from 768 it is the bottom of the detail column.
  const dock = 'sticky bottom-0 border-t border-border bg-raised/90 pb-safe backdrop-blur-xl [grid-area:dock] md:static'

  return (
    <div
      className={cn(
        'grid h-dvh min-w-0 grid-cols-[minmax(0,1fr)] grid-rows-[auto_auto_auto_minmax(0,1fr)_auto]',
        "[grid-template-areas:'head'_'stale'_'details'_'main'_'dock']",
        'xl:grid-cols-[minmax(0,1fr)_320px] xl:grid-rows-[auto_auto_minmax(0,1fr)_auto]',
        "xl:[grid-template-areas:'head_insp'_'stale_insp'_'main_insp'_'dock_insp']",
      )}
    >
      <SessionHeader detail={shown} machine={machine} onChanged={changed}>
        {!ended && <ReportView session={session} />}
        <Timeline events={data.events} />
      </SessionHeader>
      {detail.stale && <div className="px-4 pt-3 [grid-area:stale] md:px-6"><Banner kind="stale" /></div>}
      {socket && (
        <Tabs
          value={live ? tab : 'chat'}
          onValueChange={(value) => {
            const next: Tab = value === 'terminal' ? 'terminal' : 'chat'
            setTab(next)
            writeTab(next)
          }}
          className="grid min-h-0 min-w-0 grid-cols-[minmax(0,1fr)] grid-rows-[auto_minmax(0,1fr)] [grid-area:main]"
        >
          {/* ONE row for the tabs and the chat's toolbar (count, Debug): the
              Chat panel starts in the tabs' row, and ChatView's toolbar is
              the same height and keeps its items on the right, so the two
              share the line. The Terminal panel starts under it. */}
          <div className="relative z-10 col-start-1 row-start-1 self-start justify-self-start px-4 py-2 md:px-6">
            <TabsList>
              <TabsTrigger value="chat">Chat</TabsTrigger>
              {live && <TabsTrigger value="terminal">Terminal</TabsTrigger>}
            </TabsList>
          </div>
          {/* forceMount on both: xterm attaches to its container on mount,
              and the chat's stream lives in its view, so neither is
              unmounted by a tab switch. */}
          <TabsContent
            value="chat"
            forceMount
            className="col-start-1 row-span-2 row-start-1 mt-0 min-h-0 data-[state=inactive]:hidden"
          >
            <ChatView socket={socket} origin={session.origin} onTitle={setChatTitle} />
          </TabsContent>
          {live && (
            // The dock carries the claim, so the pane does not repeat
            // it. Clipped, so a pane that cannot shrink further never draws
            // under the dock.
            <TabsContent
              value="terminal"
              forceMount
              className="col-start-1 row-start-2 mt-0 min-h-0 overflow-hidden px-4 pb-3 data-[state=inactive]:hidden md:px-6"
            >
              <Terminal socket={socket} claimStrip={false} />
            </TabsContent>
          )}
        </Tabs>
      )}
      {socket && live && (
        <div className={dock}>
          {/* ControlStrip pads itself by 12px; this brings its content onto
              the header's and the tabs' 16 / 24px line. */}
          <div className="mx-auto w-full max-w-3xl px-1 md:px-3">
            <ControlStrip socket={socket} detail={data} onAnswered={changed} />
          </div>
        </div>
      )}
      {ended && (
        <section aria-labelledby={endedId} className={dock}>
          <div className="flex max-h-[50dvh] flex-col gap-2 overflow-y-auto overscroll-contain px-4 pb-3 pt-2 md:px-6">
            {/* pr: SessionHeader's Resume (or "Resume in platform") is placed
                over this line's right end. */}
            <h2
              id={endedId}
              className={cn(
                'flex min-h-12 flex-wrap items-center gap-x-2 text-body',
                session.origin === 'external' ? 'pr-48' : 'pr-28',
              )}
            >
              <span className="font-semibold">Ended</span>
              {session.end_reason && <span className="text-muted-foreground">{session.end_reason}</span>}
              <Age iso={session.ended_at} />
            </h2>
            <ReportView session={session} compact />
          </div>
        </section>
      )}
    </div>
  )
}
