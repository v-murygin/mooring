// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/-session/SessionView.tsx (MIT)

import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { useParams } from 'react-router-dom'

import { listMachines, type Machine } from '@/api/machines'
import { getSession, resumeSession, type SessionDetail } from '@/api/sessions'
import { Age } from '@/components/Age'
import { Banner } from '@/components/Banner'
import { ChatView } from '@/components/ChatView'
import { ControlStrip } from '@/components/ControlStrip'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { ReportView } from '@/components/ReportView'
import { CommandNote, ResumeDialog } from '@/components/SessionActions'
import { SessionHeader } from '@/components/SessionHeader'
import { SessionInfo } from '@/components/SessionInfo'
import { Terminal } from '@/components/Terminal'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useCommandFollow } from '@/components/useCommandFollow'
import { openSessionSocket, type SessionSocket } from '@/lib/sessionSocket'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { cn } from '@/lib/utils'
import { usePoll } from '@/usePoll'

/** A session is watched while it moves: `usePoll`'s own interval is 15 s. */
const DETAIL_INTERVAL_MS = 3000

type Tab = 'chat' | 'terminal'
const TAB_KEY = 'wm.session.tab'
const PHONE = '(max-width: 767px)'
/** From here Session info is a column beside the session, open by default. */
const COLUMN = '(min-width: 1280px)'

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

/** One session (spec 6.2). The list is the shell's sidebar now, so this is
 *  the frame alone, keyed by the id: a new id is a new frame - its poll,
 *  socket, tab, chat and Session info start clean. */
export function Session() {
  const { id = '' } = useParams()
  return <SessionFrame key={id} id={id} />
}

/** The frame (Happy's SessionView): an `h-dvh` grid, so the conversation fills
 *  what is left and the dock is the last row - it rides above the iOS keyboard
 *  and nothing scrolls the page. The areas:
 *
 *    below 1280, or info shut     from 1280 with info open
 *    head                         head  info
 *    stale                        stale info
 *    main  (1fr)                  main  info
 *    dock                         dock  info
 *
 *  The Chat / Terminal tabs sit in the header (a row of their own below 768;
 *  SessionHeader places them). `main` holds both tab panels in one cell, both
 *  mounted; the dock is a column of at most 800px, centred, as the chat is.
 *
 *  The grid is the Tabs root itself, because the header's TabsList and the
 *  panels in `main` must share one Tabs context.
 *
 *  ONE socket per screen, opened once the origin is known: it always carries
 *  the chat, and `terminal` is asked for only where a pane exists (platform
 *  and local), and the relay accepts keys only from a viewer that asked for it
 *  - so the dock, below both tabs, works on either. An external session has no
 *  pane to type into: Chat only and no controls, and the chat says why. Both
 *  tabs stay mounted: xterm attaches to its container on mount, and the chat
 *  keeps every line it was sent. An ended session's dock is the ended line,
 *  Resume and the report's preview.
 *
 *  Session info: a column from 1280, open by default and toggled by the
 *  header's info button; a sheet below 1280, shut by default. In memory only:
 *  crossing 1280 puts it back to that width's default. */
function SessionFrame({ id }: { id: string }) {
  const sessionId = Number(id)
  const detail = usePoll(() => getSession(sessionId), [sessionId])
  const machines = usePoll(listMachines)
  const { refresh } = detail
  const refreshMachines = machines.refresh
  const [tab, setTab] = useState<Tab>(firstTab)
  const [chatTitle, setChatTitle] = useState<string | null>(null)
  const infoButton = useRef<HTMLButtonElement>(null)

  const wide = useMediaQuery(COLUMN)
  const [infoOpen, setInfoOpen] = useState(wide)
  const [wasWide, setWasWide] = useState(wide)
  // Caught during render, as Disclosure catches its rising edge.
  if (wide !== wasWide) {
    setWasWide(wide)
    setInfoOpen(wide)
  }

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

  const changed = useCallback(() => {
    void refresh()
    void refreshMachines()
  }, [refresh, refreshMachines])
  // Stop's follow-up lives here, above Session info, so it is said under the
  // header whenever Session info is shut - a sheet closed while the machine
  // answers must not swallow "unreachable - not done".
  const stop = useCommandFollow(detail.data?.session.machine_name ?? '', changed)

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
  const column = wide && infoOpen

  return (
    <Tabs
      value={live ? tab : 'chat'}
      onValueChange={(value) => {
        const next: Tab = value === 'terminal' ? 'terminal' : 'chat'
        setTab(next)
        writeTab(next)
      }}
      className={cn(
        'grid h-dvh min-w-0 grid-cols-[minmax(0,1fr)] grid-rows-[auto_auto_minmax(0,1fr)_auto]',
        "[grid-template-areas:'head'_'stale'_'main'_'dock']",
        column && "grid-cols-[minmax(0,1fr)_320px] [grid-template-areas:'head_info'_'stale_info'_'main_info'_'dock_info']",
      )}
    >
      <SessionHeader
        detail={shown}
        infoOpen={infoOpen}
        onOpenInfo={() => setInfoOpen(true)}
        onToggleInfo={() => setInfoOpen((was) => !was)}
        infoRef={infoButton}
        oneTab={!live}
        tabs={socket && (
          <TabsList>
            <TabsTrigger value="chat">Chat</TabsTrigger>
            {live && <TabsTrigger value="terminal">Terminal</TabsTrigger>}
          </TabsList>
        )}
      />
      {(detail.stale || (!infoOpen && (stop.busy || stop.outcome))) && (
        <div className="flex flex-col gap-2 px-4 pt-3 [grid-area:stale] md:px-6">
          {detail.stale && <Banner kind="stale" />}
          {!infoOpen && <CommandNote busy={stop.busy} outcome={stop.outcome} />}
        </div>
      )}
      {socket && (
        <>
          {/* forceMount on both: xterm attaches to its container on mount,
              and the chat's stream lives in its view, so neither is
              unmounted by a tab switch. */}
          <TabsContent
            value="chat"
            forceMount
            className="mt-0 min-h-0 min-w-0 [grid-area:main] focus-visible:ring-inset focus-visible:ring-offset-0 data-[state=inactive]:hidden"
          >
            <ChatView socket={socket} origin={session.origin} onTitle={setChatTitle} />
          </TabsContent>
          {live && (
            // The dock carries the claim, so the pane does not repeat it.
            // Clipped, so a pane that cannot shrink further never draws under
            // the dock.
            <TabsContent
              value="terminal"
              forceMount
              className="mt-0 min-h-0 min-w-0 overflow-hidden px-4 pb-3 pt-3 [grid-area:main] focus-visible:ring-inset focus-visible:ring-offset-0 data-[state=inactive]:hidden md:px-6"
            >
              <Terminal socket={socket} claimStrip={false} />
            </TabsContent>
          )}
        </>
      )}
      {socket && live && (
        <div className="min-w-0 pb-safe [grid-area:dock]">
          <div className="mx-auto w-full max-w-[800px]">
            <ControlStrip socket={socket} detail={data} onAnswered={changed} />
          </div>
        </div>
      )}
      {ended && <EndedDock session={session} machine={machine} onChanged={changed} />}
      <SessionInfo
        detail={shown}
        machine={machine}
        onChanged={changed}
        stop={stop}
        placement={wide ? 'column' : 'sheet'}
        open={infoOpen}
        onOpenChange={setInfoOpen}
        returnFocus={infoButton}
      />
    </Tabs>
  )
}

/** An ended session's dock (Happy's InactiveArchivedHint): the ended line,
 *  ONE Resume - "Resume in platform" for a session started outside it - which
 *  opens the resume dialog, the command's follow-up, then the report's
 *  three-line preview. Resume lives only here; Session info has no Resume. */
function EndedDock({ session, machine, onChanged }: {
  session: SessionDetail['session']
  machine: Machine | null
  onChanged: () => void
}) {
  const [resuming, setResuming] = useState(false)
  const { busy, outcome, follow } = useCommandFollow(session.machine_name, onChanged)
  const endedId = useId()
  const label = session.origin === 'external' ? 'Resume in platform' : 'Resume'

  return (
    <section aria-labelledby={endedId} className="min-w-0 pb-safe [grid-area:dock]">
      <div className="mx-auto flex max-h-[50dvh] w-full max-w-[800px] flex-col gap-2.5 overflow-y-auto overscroll-contain px-4 pb-3 pt-3">
        <h2 id={endedId} className="flex flex-wrap items-center gap-x-2 px-2 text-meta text-muted-foreground">
          <span>Ended</span>
          {session.end_reason && (
            <>
              <span aria-hidden="true">·</span>
              <span>{session.end_reason}</span>
            </>
          )}
          {session.ended_at && (
            <>
              <span aria-hidden="true">·</span>
              <Age iso={session.ended_at} />
            </>
          )}
        </h2>
        <Button variant="pill" className="w-full" disabled={busy !== null} onClick={() => setResuming(true)}>
          {label}
        </Button>
        <CommandNote busy={busy} outcome={outcome} />
        <ReportView session={session} compact />
      </div>
      {resuming && (
        <ResumeDialog
          session={session}
          machine={machine}
          title={label}
          onCancel={() => setResuming(false)}
          onSubmit={(body) => {
            setResuming(false)
            void follow('Resuming', () => resumeSession(session.id, body))
          }}
        />
      )}
    </section>
  )
}
