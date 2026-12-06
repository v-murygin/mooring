import { useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import type * as React from 'react'
import { measureElement, useVirtualizer } from '@tanstack/react-virtual'
import { ArrowDown, MessagesSquare, WifiOff } from 'lucide-react'

import type { SessionOrigin } from '@/api/sessions'
import { deriveLive, usePublishLiveFacts } from '@/chat/derive'
import { FoldContext, FoldStore } from '@/chat/folds'
import { ForkAtContext } from '@/chat/forkAt'
import type { ChatFacts } from '@/chat/items'
import { ConversationItemView } from '@/chat/render/ConversationItemView'
import { RawJson } from '@/chat/render/RawJson'
import { RunSheet } from '@/chat/render/RunSheet'
import { shown } from '@/chat/visible'
import { findRun, ItemsContext, RunContext } from '@/chat/runs'
import { EmptyState } from '@/components/EmptyState'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { Toggle } from '@/components/Toggle'
import { Button } from '@/components/ui/button'
import { ChatStream } from '@/lib/chatStream'
import type { Connection, SessionSocket } from '@/lib/sessionSocket'
import { cn } from '@/lib/utils'

const DEBUG_KEY = 'wm.chat.debug'

/** How close to the end, in px, still counts as reading the end. */
const PINNED_SLACK = 48

/** A row's height, in px, until it is measured. */
const ROW_ESTIMATE = 64

/** A draw waits at most this long for a paint: a hidden tab paints nothing. */
const UNPAINTED_DRAW_MS = 250

/** The next paint, or a timer where none comes: a hidden browser tab runs no
 *  animation frame until it is shown, and jsdom without a visual mode has
 *  none, but the conversation must be drawn all the same. Whichever comes
 *  first runs `cb`, once. */
function nextFrame(cb: () => void): () => void {
  let frame: number | null = null
  let timer: number | null = null
  const cancel = () => {
    if (frame !== null) cancelAnimationFrame(frame)
    if (timer !== null) window.clearTimeout(timer)
    frame = timer = null
  }
  const run = () => {
    cancel()
    cb()
  }
  if (typeof requestAnimationFrame === 'function') frame = requestAnimationFrame(run)
  timer = window.setTimeout(run, UNPAINTED_DRAW_MS)
  return cancel
}

function readDebug(): boolean {
  try {
    return localStorage.getItem(DEBUG_KEY) === '1'
  } catch {
    return false
  }
}

function writeDebug(on: boolean): void {
  try {
    localStorage.setItem(DEBUG_KEY, on ? '1' : '0')
  } catch { /* storage blocked: the choice is not remembered */ }
}

/** What the last draw saw of the stream. */
type Drawn = { version: number; facts: ChatFacts | null; loaded: boolean }

/** A session's conversation, as chat items, over the Session screen's one socket.
 *  `ChatStream` merges each frame's updates into its item store by id; the view resumes
 *  once on mount from the last `since`. Frames are drawn at most once per animation frame,
 *  and the live facts are derived on the same beat for the composer (`LiveFactsProvider`).
 *  The list is virtualized and follows the end until the reader scrolls up ("Jump to
 *  latest") or opens or closes a fold in a list longer than the screen. It shows "Loading
 *  conversation" until the frame that ends the attach's replay is drawn, or the relay
 *  refuses the resume. Folds live in one
 *  `FoldStore` per socket, so they outlive a row's remount and "Collapse all" closes them;
 *  a subagent run opens in the run sheet. With `forkAt`, a prompt with a `fork_at` has
 *  "Fork from here". Debug adds each item's JSON under its row. */
export function ChatView({ socket, origin, onTitle, forkAt = null, offlineHelp = null }: {
  socket: SessionSocket
  origin: SessionOrigin
  onTitle: (title: string) => void
  forkAt?: React.ContextType<typeof ForkAtContext>
  /** What to check about the Mac, under the empty chat while it is offline. */
  offlineHelp?: React.ReactNode
}) {
  // A socket's own chat state: its items and which of its folds are open.
  // oxlint-disable-next-line react-hooks/exhaustive-deps -- a new socket starts a new chat
  const { stream, folds } = useMemo(() => ({ stream: new ChatStream(), folds: new FoldStore() }), [socket])
  const [drawn, setDrawn] = useState<Drawn & { socket: SessionSocket | null }>(
    { version: 0, facts: null, loaded: false, socket: null },
  )
  const [debug, setDebug] = useState(readDebug)
  const [connection, setConnection] = useState<Connection>('connecting')
  const [online, setOnline] = useState(true)
  const [refused, setRefused] = useState(false)
  // What a new socket's chat has drawn: nothing yet.
  const seen: Drawn = drawn.socket === socket ? drawn : { version: 0, facts: null, loaded: false }
  const anyOpen = useSyncExternalStore(folds.subscribe, folds.anyOpen)
  const [runKey, setRunKey] = useState<string | null>(null)

  useEffect(() => {
    socket.setChatSince(() => stream.since())
    let cancelDraw: (() => void) | null = null
    // Loaded on the draw, not on the frame: a frame waits for its paint, and the
    // empty state must not show in between.
    const draw = () => {
      cancelDraw = null
      setDrawn({ version: stream.store.version, facts: stream.facts, loaded: stream.loaded, socket })
    }
    const offs = [
      socket.onChat((frame) => {
        stream.push(frame)
        cancelDraw ??= nextFrame(draw)
        setRefused(false)
      }),
      socket.onChatError(() => {
        // No replay follows a refused resume: the chat is as loaded as it gets.
        setRefused(true)
        stream.loaded = true
        cancelDraw?.()
        draw()
      }),
      socket.onConnection(setConnection),
      socket.onAgent(setOnline),
    ]
    socket.resumeChat(stream.since())
    return () => {
      for (const off of offs) off()
      cancelDraw?.()
      socket.setChatSince(() => ({}))
    }
  }, [socket, stream])

  // `seen.version` is the store's version at the last draw: the store changes in place,
  // and its version names the change this render has seen.
  const { version, facts, loaded } = seen
  // oxlint-disable-next-line react-hooks/exhaustive-deps -- the version names the store's change
  const items = useMemo(() => shown(stream.store.top(), debug), [stream, version, debug])
  // oxlint-disable-next-line react-hooks/exhaustive-deps -- as above
  const live = useMemo(() => deriveLive(stream.store, facts), [stream, version, facts])
  const publishFacts = usePublishLiveFacts()
  useEffect(() => { publishFacts(live) }, [publishFacts, live])
  const title = facts?.title ?? null
  const titleSink = useRef(onTitle)
  useEffect(() => { titleSink.current = onTitle })
  useEffect(() => { if (title) titleSink.current(title) }, [title])

  const scroller = useRef<HTMLDivElement>(null)
  const pinned = useRef(true)
  const lastTop = useRef(0)
  // `pinned` as the screen shows it: the jump button is up while the reader
  // has let go of the end.
  const [away, setAway] = useState(false)
  const run = runKey === null ? null : findRun(stream.store, runKey)
  // A reader opening or closing a fold is reading that row: the view lets go of
  // the end, so the row stays where it was instead of jumping as it grows. A
  // list that fits the screen has no end to let go of, and a fold in the run
  // sheet leaves the chat behind it as it was.
  const sheetOpen = useRef(false)
  useEffect(() => { sheetOpen.current = run !== null })
  useEffect(() => folds.onToggle(() => {
    const el = scroller.current
    if (sheetOpen.current || !el || el.scrollHeight <= el.clientHeight) return
    pinned.current = false
    setAway(true)
  }), [folds])
  const virtualizer = useVirtualizer({
    count: items.length,
    getScrollElement: () => scroller.current,
    estimateSize: () => ROW_ESTIMATE,
    getItemKey: (index) => items[index].id,
    measureElement,
    overscan: 8,
  })
  const total = virtualizer.getTotalSize()
  useLayoutEffect(() => {
    const el = scroller.current
    if (!el || !pinned.current) return
    el.scrollTop = el.scrollHeight
    lastTop.current = el.scrollTop
  }, [total, items.length])

  const jumpToLatest = () => {
    const el = scroller.current
    if (!el) return
    pinned.current = true
    el.scrollTop = el.scrollHeight
    lastTop.current = el.scrollTop
    setAway(false)
    el.focus({ preventScroll: true })
  }

  const notices = origin === 'external' || connection === 'closed' || refused
  return (
    <FoldContext.Provider value={folds}>
      <ItemsContext.Provider value={stream.store}>
        <RunContext.Provider value={setRunKey}>
          <ForkAtContext.Provider value={forkAt}>
            <div className="flex h-full min-h-0 flex-col">
              {/* The chat's own first row: the count, Collapse all and Debug, small
                  and muted, on the right of the column; only once there is a chat to fold.
                  An offline Mac is said in the header and over the box, not here. */}
              {items.length > 0 && (
              <div className="mx-auto flex w-full max-w-[800px] shrink-0 items-center justify-end gap-2 px-4 py-1">
                <span className="text-caption text-muted-foreground">
                  <span className="num">{items.length}</span> {items.length === 1 ? 'item' : 'items'}
                </span>
                <Button
                  type="button"
                  variant="outline"
                  size="sm"
                  disabled={!anyOpen}
                  onClick={() => folds.collapseAll()}
                  className="h-7 rounded-full px-2.5 text-caption coarse:h-9"
                >
                  Collapse all
                </Button>
                <Toggle size="sm" className="h-7 px-2.5 text-caption coarse:h-9" pressed={debug} onToggle={() => { setDebug(!debug); writeDebug(!debug) }}>
                  Debug
                </Toggle>
              </div>
              )}
              {notices && (
                <div className="mx-auto flex w-full max-w-[800px] shrink-0 flex-col gap-2 px-4 pb-2">
                  {origin === 'external' && (
                    <Notice tone="idle">
                      Started outside the platform - read-only. Use Continue in panel to type here.
                    </Notice>
                  )}
                  {connection === 'closed' && (
                    <Notice tone="bad">disconnected - the session keeps going; this window is reconnecting</Notice>
                  )}
                  {refused && (
                    <Notice tone="bad">This window can no longer follow the conversation - reload the page</Notice>
                  )}
                </div>
              )}
              <div className="relative flex min-h-0 flex-1 flex-col">
                <div
                  ref={scroller}
                  role="region"
                  aria-label="Conversation"
                  // A scrolling box a keyboard can reach.
                  tabIndex={0}
                  onScroll={(e) => {
                    // Only the reader scrolling up lets go of the end: the jump to the
                    // end below, or rows growing under it, never does.
                    const el = e.currentTarget
                    if (el.scrollHeight - el.scrollTop - el.clientHeight < PINNED_SLACK) pinned.current = true
                    else if (el.scrollTop < lastTop.current) pinned.current = false
                    lastTop.current = el.scrollTop
                    setAway(!pinned.current)
                  }}
                  className="min-h-0 flex-1 overflow-y-auto overflow-x-hidden overscroll-contain focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-inset focus-visible:ring-ring"
                >
                  {items.length === 0 ? (
                    // In the middle of the chat's own area, a little above its centre (the
                    // optical one), as "Pick a session" sits in its pane.
                    <div className="mx-auto flex min-h-full w-full max-w-[800px] flex-col items-center justify-center px-4 pb-[12vh] pt-6">
                      {online && !loaded ? (
                        <Loading level="block" what="Loading conversation" />
                      ) : (
                        <EmptyState icon={online ? MessagesSquare : WifiOff} action={!online ? offlineHelp : undefined}>
                          {online ? 'No conversation yet' : 'The conversation shows when the Mac is back'}
                        </EmptyState>
                      )}
                    </div>
                  ) : (
                    <div className="relative w-full" style={{ height: total }}>
                      {virtualizer.getVirtualItems().map((row) => {
                        const item = items[row.index]
                        return (
                          <div
                            key={row.key}
                            data-index={row.index}
                            ref={virtualizer.measureElement}
                            className={cn(
                              'absolute left-0 top-0 w-full min-w-0 px-4',
                              row.index === 0 && 'pt-2',
                              row.index === items.length - 1 && 'pb-6',
                            )}
                            style={{ transform: `translateY(${row.start}px)` }}
                          >
                            <div className="mx-auto w-full min-w-0 max-w-[800px]">
                              <ConversationItemView item={item} />
                              {debug && <RawJson id={`json:${item.id}`} title={item.kind} note={item.id} value={item} />}
                            </div>
                          </div>
                        )
                      })}
                    </div>
                  )}
                </div>
                {away && items.length > 0 && (
                  // Happy's: a round floating key, bottom-centre above the dock.
                  <Button
                    type="button"
                    variant="ghost"
                    size="icon"
                    aria-label="Jump to latest"
                    onClick={jumpToLatest}
                    className="absolute bottom-4 left-1/2 size-9 -translate-x-1/2 animate-fade-in rounded-full border-hairline border-border bg-raised shadow-float hover:bg-well coarse:size-11"
                  >
                    <ArrowDown aria-hidden="true" strokeWidth={1.75} className="!size-5" />
                  </Button>
                )}
              </div>
              <RunSheet run={run} debug={debug} onClose={() => setRunKey(null)} />
            </div>
          </ForkAtContext.Provider>
        </RunContext.Provider>
      </ItemsContext.Provider>
    </FoldContext.Provider>
  )
}
