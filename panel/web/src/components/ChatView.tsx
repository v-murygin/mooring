import { useEffect, useLayoutEffect, useMemo, useRef, useState, useSyncExternalStore } from 'react'
import type * as React from 'react'
import { measureElement, useVirtualizer } from '@tanstack/react-virtual'
import { ArrowDown, MessagesSquare, WifiOff } from 'lucide-react'

import { deriveLive, usePublishLiveFacts } from '@/chat/derive'
import { FoldContext, FoldStore } from '@/chat/folds'
import { ForkAtContext } from '@/chat/forkAt'
import {
  buildConversation, conversationTitle, type ConversationItem, type FileDescriptor,
} from '@/chat/model'
import { ConversationItemView } from '@/chat/render/ConversationItemView'
import { RunSheet } from '@/chat/render/RunSheet'
import { stripAnsi } from '@/chat/render/tools/constants'
import { findRun, RunContext } from '@/chat/runs'
import { EmptyState } from '@/components/EmptyState'
import { Loading } from '@/components/Loading'
import { Notice } from '@/components/Notice'
import { Toggle } from '@/components/Toggle'
import { Button } from '@/components/ui/button'
import { ChatStream } from '@/lib/chatStream'
import type { ChatFrame, Connection, SessionSocket } from '@/lib/sessionSocket'
import { toneText } from '@/lib/tone'
import { cn } from '@/lib/utils'

const DEBUG_KEY = 'wm.chat.debug'

/** How close to the end, in px, still counts as reading the end. */
const PINNED_SLACK = 48

/** A row's height, in px, until it is measured. */
const ROW_ESTIMATE = 64

/** A draw waits at most this long for a paint: a hidden tab paints nothing. */
const UNPAINTED_DRAW_MS = 250

/** How long after the socket opens a chat with no frame yet counts as loaded: an
 *  agent that sends no "replay done" frame sends nothing at all for an empty
 *  transcript. */
const LOADED_FALLBACK_MS = 5000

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

/** A `chat` frame as the relay forwards it, verbatim from the agent: checked
 *  here, because nothing on the way rebuilds it. */
function asFrame(frame: ChatFrame): Parameters<ChatStream['push']>[0] | null {
  const file = frame.file as Record<string, unknown> | null
  const descriptor: FileDescriptor | null =
    file && typeof file.main === 'string' ? { main: file.main }
      : file && typeof file.subagent === 'string'
        ? {
          subagent: file.subagent,
          tool_use_id: typeof file.tool_use_id === 'string' ? file.tool_use_id : null,
          agent_type: typeof file.agent_type === 'string' ? file.agent_type : null,
        }
        : null
  if (!descriptor || !Array.isArray(frame.entries)) return null
  const entries = []
  for (const raw of frame.entries) {
    const e = raw as { start?: unknown; end?: unknown; line?: unknown } | null
    if (!e || !Number.isInteger(e.start) || !Number.isInteger(e.end) || typeof e.line !== 'string') return null
    entries.push({ start: e.start as number, end: e.end as number, line: e.line })
  }
  return { file: descriptor, entries }
}

const COMMAND_NAME = /<command-name>([^<]*)<\/command-name>/
const COMMAND_ARGS = /<command-args>([^<]*)<\/command-args>/
const COMMAND_STDOUT = /^\s*<local-command-stdout>([\s\S]*)<\/local-command-stdout>\s*$/
/** Nothing but tag elements (`command-name`, `command-message`, `command-args`,
 *  `skill-format`, in either order): a prompt that only quotes a tag is text.
 *  An element's body never runs past its own closing tag, so each element
 *  matches one way and the test stays linear in the prompt's length. */
const TAGS_ONLY = /^\s*(?:<([a-z][a-z-]*)>(?:(?!<\/\1>)[\s\S])*<\/\1>\s*)+$/

/** A slash command's prompt is Claude Code's tag envelope, and its output a
 *  second one: each becomes one divider, as the TUI draws them. */
function commandLabel(text: string): string | null | undefined {
  const name = TAGS_ONLY.test(text) ? COMMAND_NAME.exec(text) : null
  if (name) {
    const command = name[1].trim()
    const args = COMMAND_ARGS.exec(text)?.[1].trim()
    const label = command.startsWith('/') ? command : `/${command}`
    return args ? `${label} ${args}` : label
  }
  const stdout = COMMAND_STDOUT.exec(text)
  if (stdout) return stripAnsi(stdout[1]).trim() || null
  return undefined
}

function reshape(item: ConversationItem, debug: boolean): ConversationItem | null {
  switch (item.kind) {
    case 'attachment':
      // Context Claude Code hands the model on every turn (about 35 per full
      // session): not conversation, so only in debug.
      return debug ? item : null
    case 'user': {
      const label = commandLabel(item.text)
      if (label === undefined) return item
      return label === null ? null : { kind: 'divider', key: item.key, label }
    }
    case 'assistant':
      return {
        ...item,
        blocks: item.blocks.map((block) => block.type === 'tool'
          ? { ...block, call: { ...block.call, children: shown(block.call.children, debug) } }
          : block),
      }
    case 'subagents':
      return { ...item, runs: item.runs.map((run) => ({ ...run, children: shown(run.children, debug) })) }
    default:
      return item
  }
}

/** The conversation as the chat view draws it. The same divider twice in a
 *  row is one: `/clear` is both a prompt and a local-command entry. */
function shown(items: ConversationItem[], debug: boolean): ConversationItem[] {
  const out: ConversationItem[] = []
  for (const item of items) {
    const next = reshape(item, debug)
    if (next === null) continue
    const previous = out.at(-1)
    if (next.kind === 'divider' && previous?.kind === 'divider' && previous.label === next.label) continue
    out.push(next)
  }
  return out
}

/** A session's conversation, from its transcript, over the Session screen's one socket.
 *  `ChatStream` takes each line once and asks to re-attach when one went missing; the view
 *  resumes once on mount. Frames are drawn at most once per animation frame, and the live
 *  facts are derived on the same beat for the composer (`LiveFactsProvider`). The list is
 *  virtualized and follows the end until the reader scrolls up ("Jump to latest") or opens
 *  or closes a fold in a list longer than the screen. It shows "Loading conversation" until the first frame is drawn (the
 *  agent's empty `main` frame says the replay is done) or 5 s after the socket opens.
 *  Folds live in one `FoldStore` per socket, so they outlive a row's remount and
 *  "Collapse all" closes them; a subagent run opens in the run sheet. With `forkAt`, each
 *  prompt of that conversation has "Fork from here". */
export function ChatView({ socket, origin, onTitle, forkAt = null }: {
  socket: SessionSocket
  origin: 'platform' | 'local' | 'external'
  onTitle: (title: string) => void
  forkAt?: React.ContextType<typeof ForkAtContext>
}) {
  // A socket's own chat state: its lines and which of its folds are open.
  const { stream, folds } = useMemo(() => ({
    stream: new ChatStream({ resume: (since) => socket.resumeChat(since) }),
    folds: new FoldStore(),
  }), [socket])
  const [count, setCount] = useState(0)
  const [debug, setDebug] = useState(readDebug)
  const [connection, setConnection] = useState<Connection>('connecting')
  const [online, setOnline] = useState(true)
  const [refused, setRefused] = useState(false)
  // Which socket's chat has drawn its first frame: a new socket starts unloaded.
  const [loadedFor, setLoadedFor] = useState<SessionSocket | null>(null)
  const loaded = loadedFor === socket
  const anyOpen = useSyncExternalStore(folds.subscribe, folds.anyOpen)
  const [runKey, setRunKey] = useState<string | null>(null)

  useEffect(() => {
    socket.setChatSince(() => stream.since())
    let cancelDraw: (() => void) | null = null
    let fallback: number | null = null
    // Loaded on the draw, not on the frame: a frame waits for its paint, and the
    // empty state must not show in between.
    const draw = () => {
      cancelDraw = null
      setCount(stream.entries().length)
      setLoadedFor(socket)
    }
    const offs = [
      socket.onChat((frame) => {
        const parsed = asFrame(frame)
        if (!parsed) return
        stream.push(parsed)
        cancelDraw ??= nextFrame(draw)
        setRefused(false)
      }),
      socket.onChatError(() => setRefused(true)),
      socket.onConnection((next) => {
        setConnection(next)
        if (next === 'open' && fallback === null) fallback = window.setTimeout(() => setLoadedFor(socket), LOADED_FALLBACK_MS)
      }),
      socket.onAgent(setOnline),
    ]
    socket.resumeChat(stream.since())
    return () => {
      for (const off of offs) off()
      cancelDraw?.()
      if (fallback !== null) window.clearTimeout(fallback)
      socket.setChatSince(() => ({}))
    }
  }, [socket, stream])

  // `count` is the stream's version: its entries only grow, so the first
  // `count` of them are what this render has seen.
  const taken = useMemo(() => stream.entries().slice(0, count), [stream, count])
  const items = useMemo(() => shown(buildConversation(taken, { debug }), debug), [taken, debug])
  const title = useMemo(() => conversationTitle(taken), [taken])
  const facts = useMemo(() => deriveLive(taken), [taken])
  const publishFacts = usePublishLiveFacts()
  useEffect(() => { publishFacts(facts) }, [publishFacts, facts])
  const titleSink = useRef(onTitle)
  useEffect(() => { titleSink.current = onTitle })
  useEffect(() => { if (title) titleSink.current(title) }, [title])

  const scroller = useRef<HTMLDivElement>(null)
  const pinned = useRef(true)
  const lastTop = useRef(0)
  // `pinned` as the screen shows it: the jump button is up while the reader
  // has let go of the end.
  const [away, setAway] = useState(false)
  const run = runKey === null ? null : findRun(items, runKey)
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
    getItemKey: (index) => items[index].key,
    measureElement,
    overscan: 8,
  })
  const total = virtualizer.getTotalSize()
  // A row that appears above the others (the unlinked runs) while the reader is
  // scrolled up moves the box down by its height, and one that leaves the top moves
  // it up by its height, so the rows they read stay put.
  const head = useRef<{ first: string; second: string | null } | null>(null)
  useLayoutEffect(() => {
    const before = head.current
    head.current = items.length > 0 ? { first: items[0].key, second: items[1]?.key ?? null } : null
    const el = scroller.current
    if (!el || pinned.current || before === null || items.length === 0) return
    const sizeOf = (key: string) => virtualizer.itemSizeCache.get(key) ?? ROW_ESTIMATE
    let shift = 0
    if (items[1]?.key === before.first) shift = sizeOf(items[0].key)
    else if (items[0].key === before.second) shift = -sizeOf(before.first)
    if (shift === 0) return
    el.scrollTop = Math.max(0, el.scrollTop + shift)
    lastTop.current = el.scrollTop
  }, [items, virtualizer])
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
      <RunContext.Provider value={setRunKey}>
        <ForkAtContext.Provider value={forkAt}>
          <div className="flex h-full min-h-0 flex-col">
            {/* The chat's own first row: the count, Collapse all and Debug, small
                and muted, on the right of the column. */}
            <div className="mx-auto flex w-full max-w-[800px] shrink-0 items-center justify-end gap-3 px-4 py-2">
              <span className="text-caption text-muted-foreground">
                {!online ? <span className={toneText.warn}>Mac offline</span>
                  : <><span className="num">{items.length}</span> {items.length === 1 ? 'item' : 'items'}</>}
              </span>
              <Button
                type="button"
                variant="outline"
                size="sm"
                disabled={!anyOpen}
                onClick={() => folds.collapseAll()}
                className="rounded-full"
              >
                Collapse all
              </Button>
              <Toggle size="sm" pressed={debug} onToggle={() => { setDebug(!debug); writeDebug(!debug) }}>
                Debug
              </Toggle>
            </div>
            {notices && (
              <div className="mx-auto flex w-full max-w-[800px] shrink-0 flex-col gap-2 px-4 pb-2">
                {origin === 'external' && (
                  <Notice tone="idle">
                    Started outside the platform - read-only. Use <code className="machine" translate="no">tether run</code> or Resume in platform to type here.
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
                  <div className="mx-auto w-full max-w-[800px] px-4 py-6">
                    {online && !loaded ? (
                      <div className="flex justify-center"><Loading level="block" what="Loading conversation" /></div>
                    ) : (
                      <EmptyState icon={online ? MessagesSquare : WifiOff}>
                        {online ? 'No conversation yet' : 'Mac offline - the conversation shows when it is back'}
                      </EmptyState>
                    )}
                  </div>
                ) : (
                  <div className="relative w-full" style={{ height: total }}>
                    {virtualizer.getVirtualItems().map((row) => (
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
                          <ConversationItemView item={items[row.index]} />
                        </div>
                      </div>
                    ))}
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
            <RunSheet run={run} onClose={() => setRunKey(null)} />
          </div>
        </ForkAtContext.Provider>
      </RunContext.Provider>
    </FoldContext.Provider>
  )
}
