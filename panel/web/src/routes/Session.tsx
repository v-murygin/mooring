// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/-session/SessionView.tsx (MIT)

import { useCallback, useEffect, useId, useRef, useState } from 'react'
import { useParams } from 'react-router-dom'

import { listMachines, type Machine } from '@/api/machines'
import { getSession, resumeSession, type SessionDetail } from '@/api/sessions'
import { LiveFactsProvider } from '@/chat/derive'
import { Age } from '@/components/Age'
import { Banner } from '@/components/Banner'
import { ChangesView } from '@/components/ChangesView'
import { ChatView } from '@/components/ChatView'
import { ComposerAbove } from '@/components/composer/ComposerAbove'
import { ControlStrip } from '@/components/ControlStrip'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { ReportView } from '@/components/ReportView'
import { CommandNote, EndedDockExtras, ResumeDialog } from '@/components/SessionActions'
import { SessionHeader } from '@/components/SessionHeader'
import { SessionInfo } from '@/components/SessionInfo'
import { publishSessionTabs, type SessionTab } from '@/components/SessionTabs'
import { Terminal } from '@/components/Terminal'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useCommandFollow } from '@/components/useCommandFollow'
import { supportsFeatures } from '@/lib/agentVersion'
import { clearRestart, useModelRestart } from '@/lib/modelRestart'
import { markSeen } from '@/lib/seen'
import { openSessionSocket, type SessionSocket } from '@/lib/sessionSocket'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { cn } from '@/lib/utils'
import { usePoll } from '@/usePoll'

/** A session is watched while it moves: `usePoll`'s own interval is 15 s. */
const DETAIL_INTERVAL_MS = 3000

type Tab = SessionTab
const TABS: readonly string[] = ['chat', 'terminal', 'changes']
const TAB_KEY = 'wm.session.tab'
const PHONE = '(max-width: 767px)'
/** From here Session info is a column beside the session, open by default. */
const COLUMN = '(min-width: 1280px)'

function readTab(): Tab | null {
  try {
    const stored = localStorage.getItem(TAB_KEY)
    return stored !== null && TABS.includes(stored) ? (stored as Tab) : null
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
  // `/sessions/new` and the like name no session: nothing to ask core for.
  if (!/^[1-9]\d*$/.test(id)) return <Refusal text={NO_SUCH_SESSION} />
  return <SessionFrame key={id} id={id} />
}

const NO_SUCH_SESSION = 'No such session'

function Refusal({ text }: { text: string }) {
  return (
    <div className="min-w-0 px-4 pt-safe md:px-6">
      <div className="pt-4"><Notice>{text}</Notice></div>
    </div>
  )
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
 *  Changes (spec P6) is a third tab wherever the machine's agent is 0.4.0 or
 *  later - beside Chat alone for an ended or external session. Its panel is
 *  mounted only while open: it reads the Mac when it is looked at.
 *
 *  Opening the session marks it read in this browser (spec P1), and every
 *  detail poll moves that mark to the newest activity.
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

  // What the tabs are, for the parts outside this frame (SessionTabs). Read
  // from the detail once it is there; before that, none are offered.
  const session0 = detail.data?.session
  const machine0 = machines.data?.find((m) => m.id === session0?.machine_id) ?? null
  const live0 = terminal && session0 !== undefined && session0.state !== 'ended'
  const features0 = supportsFeatures(machine0?.agent_version)
  const available: Tab[] = session0 === undefined ? []
    : ['chat', ...(live0 ? ['terminal' as const] : []), ...(features0 ? ['changes' as const] : [])]
  const shown0: Tab = available.includes(tab) ? tab : 'chat'
  const availableKey = available.join(',')
  useEffect(() => {
    if (!availableKey) return
    const offered = availableKey.split(',') as Tab[]
    publishSessionTabs({
      tab: shown0,
      available: offered,
      openTab(next) {
        if (!offered.includes(next)) return
        setTab(next)
        writeTab(next)
      },
    })
  }, [shown0, availableKey])
  useEffect(() => () => publishSessionTabs(null), [])

  const lastActivity = detail.data?.session.last_activity_at
  useEffect(() => {
    if (lastActivity) markSeen(sessionId, lastActivity)
  }, [sessionId, lastActivity])

  // Answers once both reads have: the archive press waits on it (useArchiveToggle).
  const changed = useCallback(() => Promise.all([refresh(), refreshMachines()]), [refresh, refreshMachines])
  // Stop's follow-up lives here, above Session info, so it is said under the
  // header whenever Session info is shut - a sheet closed while the machine
  // answers must not swallow "unreachable - not done".
  const stop = useCommandFollow(detail.data?.session.machine_name ?? '', changed)
  // A model or effort restart from the composer's chip (spec P2): its row
  // ends partway through, which takes the composer away, so it is said here
  // - and every step re-reads the detail, so the dock follows it at once.
  const restart = useModelRestart(sessionId)
  const restartStep = useRef(restart.step)
  useEffect(() => {
    if (restartStep.current === restart.step) return
    restartStep.current = restart.step
    void refresh()
  }, [restart.step, refresh])
  useEffect(() => () => clearRestart(sessionId), [sessionId])
  // A finished restart's note is about the generation it failed on: once the
  // row is a newer generation (a Resume or a start went through), it is about
  // nothing and goes. A dock Resume clears it as it is pressed, too. Not keyed
  // on the state: the refresh that follows the failure can still move it
  // (idle to ended), and that must not take the note away unread.
  const generation = detail.data?.session.generation ?? null
  const saidAt = useRef<number | null>(null)
  useEffect(() => {
    if (restart.busy !== null || restart.outcome === null) {
      saidAt.current = null
      return
    }
    if (saidAt.current === null) saidAt.current = generation
    else if (generation !== saidAt.current) clearRestart(sessionId)
  }, [restart.busy, restart.outcome, generation, sessionId])

  if (detail.data === null) {
    if (detail.error) return <Refusal text={detail.error.message || 'core did not answer'} />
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
  const machine = machine0
  const ended = session.state === 'ended'
  const live = live0
  const features = features0
  const column = wide && infoOpen
  const shownTab = shown0

  return (
    <LiveFactsProvider>
      <Tabs
        value={shownTab}
        onValueChange={(value) => {
          const next: Tab = TABS.includes(value) ? (value as Tab) : 'chat'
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
          oneTab={!live && !features}
          tabs={socket && (
            <TabsList>
              <TabsTrigger value="chat">Chat</TabsTrigger>
              {live && <TabsTrigger value="terminal">Terminal</TabsTrigger>}
              {features && <TabsTrigger value="changes">Changes</TabsTrigger>}
            </TabsList>
          )}
        />
        {(detail.stale || (!infoOpen && (stop.busy || stop.outcome)) || restart.busy || restart.outcome) && (
          <div className="flex flex-col gap-2 px-4 pt-3 [grid-area:stale] md:px-6">
            {detail.stale && <Banner kind="stale" />}
            {!infoOpen && <CommandNote busy={stop.busy} outcome={stop.outcome} />}
            <CommandNote busy={restart.busy} outcome={restart.outcome} />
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
            {features && (
              // Not forceMount: the Changes view asks the Mac when it opens.
              <TabsContent
                value="changes"
                className="mt-0 min-h-0 min-w-0 overflow-y-auto overscroll-contain [grid-area:main] focus-visible:ring-inset focus-visible:ring-offset-0"
              >
                <ChangesView session={session} />
              </TabsContent>
            )}
          </>
        )}
        {socket && live && (
          <div className="min-w-0 pb-safe [grid-area:dock]">
            <div className="mx-auto w-full max-w-[800px]">
              <ControlStrip socket={socket} detail={data} onAnswered={changed} features={features} machine={machine} />
            </div>
          </div>
        )}
        {/* An external session has no dock, but its todo bar and context
            gauge are read-only facts the chat brings (spec P3). */}
        {socket && session.origin === 'external' && !ended && (
          <div className="min-w-0 pb-safe [grid-area:dock]">
            <div className="mx-auto w-full max-w-[800px] px-3 pb-2">
              <ComposerAbove gauge />
            </div>
          </div>
        )}
        {ended && <EndedDock session={session} machine={machine} onChanged={changed} restarting={restart.busy !== null} />}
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
    </LiveFactsProvider>
  )
}

/** An ended session's dock (Happy's InactiveArchivedHint): the ended line,
 *  ONE Resume - "Resume in platform" for a session started outside it - which
 *  opens the resume dialog, the command's follow-up, then the report's
 *  three-line preview. Resume lives only here; Session info has no Resume. */
function EndedDock({ session, machine, onChanged, restarting }: {
  session: SessionDetail['session']
  machine: Machine | null
  onChanged: () => unknown
  /** A model restart has ended the row and is about to resume it: a second
   *  Resume now would race it. */
  restarting: boolean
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
        <div className="flex min-w-0 items-center gap-2">
          <Button variant="pill" className="w-full min-w-0 flex-1" disabled={busy !== null || restarting} onClick={() => setResuming(true)}>
            {label}
          </Button>
          <EndedDockExtras session={session} onChanged={onChanged} />
        </div>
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
            clearRestart(session.id)
            void follow('Resuming', () => resumeSession(session.id, body))
          }}
        />
      )}
    </section>
  )
}
