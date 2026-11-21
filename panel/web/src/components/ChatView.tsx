import { useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react'
import { measureElement, useVirtualizer } from '@tanstack/react-virtual'

import {
  buildConversation, conversationTitle, type ConversationItem, type FileDescriptor,
} from '@/chat/model'
import { ConversationItemView } from '@/chat/render/ConversationItemView'
import { stripAnsi } from '@/chat/render/tools/constants'
import { EmptyState } from '@/components/EmptyState'
import { Notice } from '@/components/Notice'
import { Toggle } from '@/components/Toggle'
import { ChatStream } from '@/lib/chatStream'
import type { ChatFrame, Connection, SessionSocket } from '@/lib/sessionSocket'
import { toneText } from '@/lib/tone'

const DEBUG_KEY = 'wm.chat.debug'

/** How close to the end, in px, still counts as reading the end. */
const PINNED_SLACK = 48

/** The next paint, or a timer where there is none (jsdom without a visual mode). */
function nextFrame(cb: () => void): () => void {
  if (typeof requestAnimationFrame === 'function') {
    const id = requestAnimationFrame(() => cb())
    return () => cancelAnimationFrame(id)
  }
  const id = window.setTimeout(cb, 16)
  return () => window.clearTimeout(id)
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
    case 'subagent':
      return { ...item, children: shown(item.children, debug) }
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

/** A session's conversation, from its transcript (spec 11.2).
 *
 *  The stream arrives on the Session screen's one socket, and the view says
 *  where it stands: the socket reads `since` for the `chat-resume` it sends
 *  after every open and every `chat-reattach`, and `ChatStream` takes each
 *  line once and asks to re-attach when one went missing. The view also
 *  resumes once on mount, for a socket that opened before it was there.
 *
 *  Frames are taken as they arrive but drawn at most once per animation frame:
 *  a replay is hundreds of frames, and each draw rebuilds the whole
 *  conversation.
 *
 *  The list is virtualized - a long session is thousands of rows - with each
 *  row measured as drawn, and it scrolls inside its own box. It follows the
 *  end while the reader is at the end, and stays put once they scroll up. */
export function ChatView({ socket, origin, onTitle }: {
  socket: SessionSocket
  origin: 'platform' | 'local' | 'external'
  onTitle: (title: string) => void
}) {
  const stream = useMemo(() => new ChatStream({ resume: (since) => socket.resumeChat(since) }), [socket])
  const [count, setCount] = useState(0)
  const [debug, setDebug] = useState(readDebug)
  const [connection, setConnection] = useState<Connection>('connecting')
  const [online, setOnline] = useState(true)
  const [refused, setRefused] = useState(false)

  useEffect(() => {
    socket.setChatSince(() => stream.since())
    let cancelDraw: (() => void) | null = null
    const draw = () => {
      cancelDraw = null
      setCount(stream.entries().length)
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

  // `count` is the stream's version: its entries only grow, so the first
  // `count` of them are what this render has seen.
  const taken = useMemo(() => stream.entries().slice(0, count), [stream, count])
  const items = useMemo(() => shown(buildConversation(taken, { debug }), debug), [taken, debug])
  const title = useMemo(() => conversationTitle(taken), [taken])
  const titleSink = useRef(onTitle)
  useEffect(() => { titleSink.current = onTitle })
  useEffect(() => { if (title) titleSink.current(title) }, [title])

  const scroller = useRef<HTMLDivElement>(null)
  const pinned = useRef(true)
  const lastTop = useRef(0)
  const virtualizer = useVirtualizer({
    count: items.length,
    getScrollElement: () => scroller.current,
    estimateSize: () => 64,
    getItemKey: (index) => items[index].key,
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

  return (
    <div className="space-y-2">
      {origin === 'external' && (
        <Notice tone="idle">
          Started outside the platform - read-only. Use <code className="machine">wm run</code> or Resume in platform to type here.
        </Notice>
      )}
      <div className="flex flex-wrap items-center justify-between gap-2">
        <span className="text-meta text-muted-foreground">
          {!online ? <span className={toneText.warn}>Mac offline</span>
            : <><span className="machine">{items.length}</span> {items.length === 1 ? 'item' : 'items'}</>}
        </span>
        <Toggle size="sm" pressed={debug} onToggle={() => { setDebug(!debug); writeDebug(!debug) }}>
          Debug
        </Toggle>
      </div>
      {connection === 'closed' && (
        <Notice tone="bad">disconnected - the session keeps going; this window is reconnecting</Notice>
      )}
      {refused && (
        <Notice tone="bad">This window can no longer follow the conversation - reload the page</Notice>
      )}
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
        }}
        className="h-[70dvh] min-h-64 overflow-y-auto overflow-x-hidden overscroll-contain rounded-lg border border-border bg-surface focus-visible:outline-none focus-visible:ring-2 focus-visible:ring-ring"
      >
        {items.length === 0 ? (
          <div className="p-3">
            <EmptyState>
              {online ? 'No conversation yet' : 'Mac offline - the conversation shows when it is back'}
            </EmptyState>
          </div>
        ) : (
          <div className="relative w-full" style={{ height: total }}>
            {virtualizer.getVirtualItems().map((row) => (
              <div
                key={row.key}
                data-index={row.index}
                ref={virtualizer.measureElement}
                className="absolute left-0 top-0 w-full min-w-0 px-3 py-2"
                style={{ transform: `translateY(${row.start}px)` }}
              >
                <ConversationItemView item={items[row.index]} />
              </div>
            ))}
          </div>
        )}
      </div>
    </div>
  )
}
