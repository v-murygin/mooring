// Adapted from slopus/happy@b5acacffc1a6b1a8643c565e1b8a14aa8369ea81 packages/happy-app/sources/-session/SessionView.tsx (MIT)

import { useCallback, useEffect, useId, useMemo, useRef, useState } from 'react'
import { useParams } from 'react-router-dom'

import { listMachines, type Machine } from '@/api/machines'
import { getSession, resumeSession, type SessionDetail } from '@/api/sessions'
import { SessionRunningContext } from '@/chat/clock'
import { LiveFactsProvider } from '@/chat/derive'
import { Age } from '@/components/Age'
import { Banner } from '@/components/Banner'
import { ChangesView } from '@/components/ChangesView'
import { ChatView } from '@/components/ChatView'
import { ComposerAbove } from '@/components/composer/ComposerAbove'
import { ControlStrip } from '@/components/ControlStrip'
import { CopyLine } from '@/components/CopyLine'
import { ForkDialog } from '@/components/ForkDialog'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { ReportView } from '@/components/ReportView'
import { CommandNote, EndedDockExtras, PausedNotice, ResumeDialog } from '@/components/SessionActions'
import { OfflineHelp } from '@/components/OfflineHelp'
import { SessionHeader } from '@/components/SessionHeader'
import { SessionInfo } from '@/components/SessionInfo'
import { publishSessionTabs, type SessionTab } from '@/components/SessionTabs'
import { Button } from '@/components/ui/button'
import { Skeleton } from '@/components/ui/skeleton'
import { Tabs, TabsContent, TabsList, TabsTrigger } from '@/components/ui/tabs'
import { useCommandFollow, type CommandFollow } from '@/components/useCommandFollow'
import { canSession } from '@/lib/agents'
import { FORK_AT_VERSION, supportsFeatures } from '@/lib/agentVersion'
import { clearRestart, useModelRestart } from '@/lib/modelRestart'
import { markSeen } from '@/lib/seen'
import { openSessionSocket, type SessionSocket } from '@/lib/sessionSocket'
import { useMediaQuery } from '@/lib/useMediaQuery'
import { usePresence } from '@/lib/usePresence'
import { cn } from '@/lib/utils'
import { usePoll } from '@/usePoll'

/** A session is watched while it moves: `usePoll`'s own interval is 15 s. */
const DETAIL_INTERVAL_MS = 3000

type Tab = SessionTab
const TABS: readonly string[] = ['chat', 'changes']
const TAB_KEY = 'wm.session.tab'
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

/** The viewer's last choice, else Chat. */
function firstTab(): Tab {
  return readTab() ?? 'chat'
}

/** One session. The list is the shell's sidebar now, so this is the frame alone, keyed by the
 *  id: a new id is a new frame - its poll, socket, tab, chat and Session info start clean. */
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

/** The frame (Happy's SessionView): an `h-dvh` grid (head, stale, main, dock; plus an info
 *  column from 1280 while info is open), so the dock rides above the iOS keyboard and the
 *  page never scrolls. The grid is the Tabs root, so the header's TabsList and the panels
 *  share one context. The chat stays mounted under a tab switch, as it keeps its lines;
 *  Changes, for an agent of 0.4.0 or later, mounts only while open.
 *
 *  ONE socket per screen: chat always, so the dock works under either tab, and it says
 *  whether the owner is watching (`usePresence`). Opening the session marks it read, and each
 *  detail poll moves the mark. Session info is a column from 1280 (open by default) and a
 *  sheet below. */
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
  const [socket, setSocket] = useState<SessionSocket | null>(null)
  useEffect(() => {
    if (!known) return
    const opened = openSessionSocket(id, { chat: true })
    setSocket(opened)
    return () => {
      opened.close()
      setSocket(null)
    }
  }, [id, known])
  usePresence(socket)

  // What the tabs are, for the parts outside this frame (SessionTabs). Read
  // from the detail once it is there; before that, none are offered.
  const session0 = detail.data?.session
  const machine0 = machines.data?.find((m) => m.id === session0?.machine_id) ?? null
  const live0 = origin === 'platform' && session0 !== undefined && session0.state !== 'ended'
  const features0 = supportsFeatures(machine0?.agent_version)
  const available: Tab[] = session0 === undefined ? []
    : ['chat', ...(features0 ? ['changes' as const] : [])]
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
  // A dock's Resume or Continue in panel: core makes the row a live platform one as the
  // resume is posted, so the dock goes at the next poll; its follow-up lives here so
  // "Continuing..." and a failure stay said under the header once the dock is gone.
  const resume = useCommandFollow(detail.data?.session.machine_name ?? '', changed)
  // An effort restart from the composer's chip, or a pinned session going on as
  // another account from the paused notice: its row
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
  // "Fork from here" on a prompt with a `fork_at` opens the Fork dialog with it, as Session
  // info's Fork does for the whole conversation. Only for a session whose agent forks at a
  // message (`fork_at`) on a Mooring agent that cuts a fork (0.8.0); otherwise no key.
  const [forkAt, setForkAt] = useState<string | null>(null)
  const cuts = supportsFeatures(machine0?.agent_version, FORK_AT_VERSION) && detail.data != null && canSession(detail.data.session, machine0, 'fork_at')
  const forkFromChat = useMemo(() => (cuts ? { fork: setForkAt } : null), [cuts])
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
  const shown = session.title || session.agent_title || !chatTitle ? data : { ...data, session: { ...session, title: chatTitle } }
  const machine = machine0
  const ended = session.state === 'ended'
  const live = live0
  const features = features0
  const column = wide && infoOpen
  const shownTab = shown0
  // the docks say the resume's note while they are shown
  const resumeInDock = ended || session.origin === 'external'
  const resumeNote = !resumeInDock && (resume.busy || resume.outcome)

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
          oneTab={!features}
          tabs={socket && (
            <TabsList>
              <TabsTrigger value="chat">Chat</TabsTrigger>
              {features && <TabsTrigger value="changes">Changes</TabsTrigger>}
            </TabsList>
          )}
        />
        {(detail.stale || session.handoff_pending || (!infoOpen && (stop.busy || stop.outcome)) || restart.busy || restart.outcome || resumeNote) && (
          <div className="flex flex-col gap-2 px-4 pt-3 [grid-area:stale] md:px-6">
            {detail.stale && <Banner kind="stale" />}
            {session.handoff_pending && (
              <Notice tone="idle">{`Continues on ${session.machine_name} once this turn ends`}</Notice>
            )}
            {!infoOpen && <CommandNote busy={stop.busy} outcome={stop.outcome} />}
            <CommandNote busy={restart.busy} outcome={restart.outcome} />
            {!resumeInDock && <CommandNote busy={resume.busy} outcome={resume.outcome} />}
          </div>
        )}
        {socket && (
          <>
            {/* forceMount: the chat's stream lives in its view, so a tab
                switch does not unmount it. */}
            <TabsContent
              value="chat"
              forceMount
              className="mt-0 min-h-0 min-w-0 [grid-area:main] focus-visible:ring-inset focus-visible:ring-offset-0 data-[state=inactive]:hidden"
            >
              {/* A running tool row counts its seconds only while the session runs. */}
              <SessionRunningContext.Provider value={session.state === 'running'}>
                <ChatView socket={socket} origin={session.origin} onTitle={setChatTitle} forkAt={forkFromChat}
                  offlineHelp={machine && <OfflineHelp machine={machine} variant="sheet" />} />
              </SessionRunningContext.Provider>
            </TabsContent>
            {features && (
              // Not forceMount: the Changes view asks the Mac when it opens.
              <TabsContent
                value="changes"
                className="mt-0 min-h-0 min-w-0 overflow-y-auto overscroll-contain [grid-area:main] focus-visible:ring-inset focus-visible:ring-offset-0"
              >
                <ChangesView session={session} offlineHelp={machine && <OfflineHelp machine={machine} variant="sheet" />} />
              </TabsContent>
            )}
          </>
        )}
        {socket && live && (
          <div className="min-w-0 pb-safe [grid-area:dock]">
            <div className="mx-auto w-full max-w-[800px]">
              {session.last_error === 'usage_limit' && machine && (
                <div className="px-3 pt-2">
                  <PausedNotice session={session} machine={machine} onChanged={changed} />
                </div>
              )}
              <ControlStrip socket={socket} detail={data} onAnswered={changed} features={features} machine={machine} />
            </div>
          </div>
        )}
        {/* An external session has no dock, but its todo bar and context
            gauge are read-only facts the chat brings. */}
        {socket && session.origin === 'external' && !ended && (
          <div className="min-w-0 pb-safe [grid-area:dock]">
            <div className="mx-auto w-full max-w-[800px] px-3 pb-2">
              <ComposerAbove gauge />
              <ExternalDock session={session} machine={machine} resume={resume} />
            </div>
          </div>
        )}
        {ended && <EndedDock session={session} machine={machine} onChanged={changed} resume={resume} restarting={restart.busy !== null} />}
        <SessionInfo
          detail={shown}
          machine={machine}
          onChanged={changed}
          stop={stop}
          socket={socket}
          placement={wide ? 'column' : 'sheet'}
          open={infoOpen}
          onOpenChange={setInfoOpen}
          returnFocus={infoButton}
        />
        {forkAt && <ForkDialog session={session} forkAt={forkAt} onCancel={() => setForkAt(null)} />}
      </Tabs>
    </LiveFactsProvider>
  )
}

/** An ended session's dock (Happy's InactiveArchivedHint): the ended line,
 *  ONE Resume - "Continue in panel" for a session started outside it - which
 *  opens the resume dialog, the command's follow-up, then the report's
 *  three-line preview. A session handed to its Mac (end `handed_off`) says "Continued on
 *  <Mac>" with the folder and the two commands to copy, ids only. Resume lives only here;
 *  Session info has no Resume. */
function EndedDock({ session, machine, onChanged, resume, restarting }: {
  session: SessionDetail['session']
  machine: Machine | null
  onChanged: () => unknown
  /** The Resume's follow-up, held by SessionFrame. */
  resume: CommandFollow
  /** A model restart has ended the row and is about to resume it: a second
   *  Resume now would race it. */
  restarting: boolean
}) {
  const [resuming, setResuming] = useState(false)
  const { busy, outcome, follow } = resume
  const endedId = useId()
  const external = session.origin === 'external'
  const label = external ? 'Continue in panel' : 'Resume'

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
        {session.end_reason === 'handed_off' && <HandedOff session={session} />}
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
            void follow(external ? 'Continuing' : 'Resuming', () => resumeSession(session.id, body))
          }}
        />
      )}
    </section>
  )
}

/** A session handed to its Mac: where it went, its folder, and what to type there. The
 *  commands hold ids only; the folder is shown beside them, never inside one. */
function HandedOff({ session }: { session: SessionDetail['session'] }) {
  return (
    <div className="flex min-w-0 flex-col gap-2 px-2">
      <p className="text-body">{`Continued on ${session.machine_name}`}</p>
      <p className="machine break-all text-meta text-muted-foreground" translate="no">{session.cwd}</p>
      <CopyLine block value={`mooring continue ${session.id}`} label="mooring continue" />
      {session.continue_command && (
        <CopyLine block value={session.continue_command} label="continue command" />
      )}
    </div>
  )
}

/** A session started outside the platform and still running: Continue in panel, which
 *  stops it on its Mac and resumes it here. Core takes it only when the session is idle
 *  with no dialog open; otherwise the button is off and says what it waits for. */
function ExternalDock({ session, machine, resume }: {
  session: SessionDetail['session']
  machine: Machine | null
  /** The Continue's follow-up, held by SessionFrame. */
  resume: CommandFollow
}) {
  const [continuing, setContinuing] = useState(false)
  const { busy, outcome, follow } = resume
  // an open dialog turns the session needs_input, so the markers decide first
  const dialog = session.markers.length > 0
  const ready = session.state === 'idle' && !dialog
  const wait = ready ? null
    : dialog ? `A dialog is open in the terminal on ${session.machine_name}` : 'Once this turn ends'

  return (
    <div className="flex min-w-0 flex-col gap-2 pt-2">
      <div className="flex min-w-0 items-center gap-3">
        <Button variant="pill" className="min-w-0 flex-1" disabled={!ready || busy !== null}
          onClick={() => setContinuing(true)}>
          Continue in panel
        </Button>
        {wait && <p className="min-w-0 text-meta text-muted-foreground">{wait}</p>}
      </div>
      <CommandNote busy={busy} outcome={outcome} />
      {continuing && (
        <ResumeDialog
          session={session}
          machine={machine}
          title="Continue in panel"
          onCancel={() => setContinuing(false)}
          onSubmit={(body) => {
            setContinuing(false)
            clearRestart(session.id)
            void follow('Continuing', () => resumeSession(session.id, body))
          }}
        />
      )}
    </div>
  )
}
