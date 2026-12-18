import { fetchJson } from '@/api/client'
import { sessionSocketUrl } from '@/api/sessions'
import type { ChatFacts, ItemUpdate } from '@/chat/items'

export type Connection = 'connecting' | 'open' | 'closed'
/** The relay's answer to one acked frame. `reason` is the relay's or the agent's (`stale`:
 *  the request is gone, or Claude stopped before it got the frame; `busy`: Claude has not
 *  answered the start yet, or the agent is reconnecting; `too_long`; `bad_decision`;
 *  `model_command`; `bad_mode`; `forbidden`: a mode the Mac does not allow; `unknown_model`:
 *  a model the Mac does not offer; `refused`: Claude answered a mode or model change with
 *  an error; `start_only`: an agent that takes its mode only at the start (OpenCode);
 *  `not_mapped`: the session is not on that Mac's agent; `offline`: the agent is not
 *  connected) or one of this socket's own: `not_connected` (the socket was not open, nothing
 *  was sent) and `not_confirmed` (no answer in 10 s, or the socket dropped: the
 *  frame may or may not have arrived). `queued`: a prompt sent during a turn, which Claude
 *  reads when the turn ends. `steered`: true for a prompt that went into the running turn
 *  (Codex), false for one that started a turn because the last had just ended. `next_turn`:
 *  a mode, model or effort change the next turn takes (true) or the agent took at once. */
export type Ack = { ok: boolean; reason?: string; queued?: boolean; steered?: boolean; next_turn?: boolean }
/** The whole answer of a question: its text as the agent takes it, per question text. */
export type Answers = Record<string, string>
/** A `chat` frame as the relay sends it, verbatim from the agent: chat item updates, the
 *  facts beside them, the `since` of a transcript read, and on the last frame of an
 *  attach's replay `replay_done` (docs/reference/chat-items.md). `ChatStream` checks it. */
export type ChatFrame = {
  t: 'chat'
  items: ItemUpdate[]
  facts?: ChatFacts
  since?: Record<string, number>
  replay_done?: boolean
  reset?: boolean
}

export interface SessionSocket {
  /** The owner's text as ONE acked frame: it is a JSON string all the way, never keys. */
  sendPrompt(text: string): Promise<Ack>
  /** A decision (`allow`, `allow_always`, `deny`) or the whole answer of a question, for
   *  the request core returned. */
  decide(requestId: string, outcome: string | Answers): Promise<Ack>
  /** Stops the turn that runs. */
  interrupt(): Promise<Ack>
  /** Changes the permission mode of the running session (one of Mooring's names). */
  setMode(mode: string): Promise<Ack>
  /** Changes the model of the running session, with no restart (a catalog `value`), and with
   *  `effort` its effort too, for an agent with `live_effort`. */
  setModel(model: string, effort?: string): Promise<Ack>
  onAgent(cb: (online: boolean) => void): () => void
  onConnection(cb: (c: Connection) => void): () => void
  onChat(cb: (frame: ChatFrame) => void): () => void
  onChatReattach(cb: () => void): () => void
  /** The relay refused this tab's `chat-resume` (its `since` is out of bounds):
   *  nothing is attached until the page is reloaded. */
  onChatError(cb: () => void): () => void
  resumeChat(since: Record<string, number>): void
  /** Where the chat view stands: read for the `chat-resume` this socket sends
   *  after every open and on every `chat-reattach` (`{}` until it is set). */
  setChatSince(fn: () => Record<string, number>): void
  /** Whether the owner is watching this session now (`usePresence`): sent at once while
   *  the socket is open, and again on every open. The relay never answers it. */
  setPresence(active: boolean): void
  close(): void
}

const ACK_TIMEOUT_MS = 10_000
const NOT_CONNECTED: Ack = { ok: false, reason: 'not_connected' }
const NOT_CONFIRMED: Ack = { ok: false, reason: 'not_confirmed' }
const FIRST_RETRY_MS = 1000
const MAX_RETRY_MS = 30_000

type Listeners<T> = Set<(value: T) => void>

function subscribe<T>(set: Listeners<T>, cb: (value: T) => void, now?: () => T | undefined) {
  set.add(cb)
  const value = now?.()
  if (value !== undefined) cb(value)
  return () => { set.delete(cb) }
}

function emit<T>(set: Listeners<T>, value: T) {
  for (const cb of [...set]) cb(value)
}

/** One browser connection to `/ws/session/<id>` for a whole screen.
 *
 *  It reconnects, and `onConnection` reports `closed` the moment a socket drops. Each new
 *  socket asks for its stream first; with `chat`, `chat-resume` carries `setChatSince`'s
 *  offsets, as does the answer to the relay's `chat-reattach`. Two drops with no open
 *  between them ask `/_api/config` once, which reloads the page on an expired Access
 *  session. The on* calls hand a new listener the current state at once. */
export function openSessionSocket(
  sessionId: string,
  streams: { chat: boolean },
): SessionSocket {
  const agentL: Listeners<boolean> = new Set()
  const connL: Listeners<Connection> = new Set()
  const chatL: Listeners<ChatFrame> = new Set()
  const reattachL: Listeners<void> = new Set()
  const chatErrorL: Listeners<void> = new Set()
  const pending = new Map<string, { resolve: (v: Ack) => void; timer: number }>()

  let ws: WebSocket | null = null
  let agent: boolean | undefined
  let connection: Connection = 'connecting'
  let closed = false
  let opened = false
  let retries = 0
  let failedOpens = 0
  let retryTimer: number | undefined
  let chatSince: () => Record<string, number> = () => ({})
  let presence: boolean | undefined

  const setConnection = (next: Connection) => {
    connection = next
    emit(connL, connection)
  }
  const isOpen = () => ws !== null && ws.readyState === WebSocket.OPEN
  const send = (frame: unknown) => ws?.send(JSON.stringify(frame))

  function settle(ack: string, result: Ack) {
    const entry = pending.get(ack)
    if (!entry) return
    pending.delete(ack)
    window.clearTimeout(entry.timer)
    entry.resolve(result)
  }
  const settleAll = () => {
    for (const ack of [...pending.keys()]) settle(ack, NOT_CONFIRMED)
  }

  function acked(frame: Record<string, unknown>): Promise<Ack> {
    if (!isOpen()) return Promise.resolve(NOT_CONNECTED)
    const ack = crypto.randomUUID()
    return new Promise<Ack>((resolve) => {
      const timer = window.setTimeout(() => settle(ack, NOT_CONFIRMED), ACK_TIMEOUT_MS)
      pending.set(ack, { resolve, timer })
      send({ ...frame, ack })
    })
  }

  function onFrame(raw: unknown) {
    if (typeof raw !== 'string') return
    let frame: Record<string, unknown>
    try {
      const parsed: unknown = JSON.parse(raw)
      if (!parsed || typeof parsed !== 'object') return
      frame = parsed as Record<string, unknown>
    } catch {
      return
    }
    switch (frame.t) {
      case 'agent':
        agent = frame.online === true
        emit(agentL, agent)
        break
      case 'ack':
        if (typeof frame.ack === 'string') {
          settle(frame.ack, frame.ok === true ? {
            ok: true,
            ...(frame.queued === true ? { queued: true } : {}),
            ...(typeof frame.steered === 'boolean' ? { steered: frame.steered } : {}),
            ...(typeof frame.next_turn === 'boolean' ? { next_turn: frame.next_turn } : {}),
          } : { ok: false, ...(typeof frame.reason === 'string' ? { reason: frame.reason } : {}) })
        }
        break
      case 'chat':
        emit(chatL, frame as unknown as ChatFrame)
        break
      case 'chat-reattach':
        if (streams.chat) send({ t: 'chat-resume', since: chatSince() })
        emit(reattachL, undefined)
        break
      case 'chat-error':
        emit(chatErrorL, undefined)
        break
      case 'error':
        // The relay did not know a frame. It names no ack, so a pending call
        // settles at its own timeout; nothing from the frame is kept or logged.
        break
    }
  }

  function connect() {
    // `connecting` only before the first open; a retry stays `closed` until it
    // opens, so the disconnected notice does not blink away on every attempt.
    opened = false
    const socket = new WebSocket(sessionSocketUrl(Number(sessionId)))
    ws = socket
    socket.onopen = () => {
      opened = true
      retries = 0
      failedOpens = 0
      socket.send(JSON.stringify({ t: 'streams', chat: streams.chat }))
      // The browser's resume is the only thing that attaches a chat: a new
      // socket has none until it says where it stands.
      if (streams.chat) socket.send(JSON.stringify({ t: 'chat-resume', since: chatSince() }))
      if (presence !== undefined) socket.send(JSON.stringify({ t: 'presence', active: presence }))
      setConnection('open')
    }
    socket.onmessage = (event) => onFrame(event.data)
    socket.onclose = () => {
      if (ws !== socket) return
      ws = null
      settleAll()
      if (closed) return
      setConnection('closed')
      if (!opened) {
        failedOpens += 1
        if (failedOpens % 2 === 0) fetchJson('/config').catch(() => {})
      }
      const base = Math.min(MAX_RETRY_MS, FIRST_RETRY_MS * 2 ** retries)
      retries += 1
      const delay = Math.min(MAX_RETRY_MS, base * (0.8 + Math.random() * 0.4))
      retryTimer = window.setTimeout(connect, delay)
    }
  }

  connect()

  return {
    sendPrompt: (text) => acked({ t: 'prompt', text }),
    decide: (requestId, outcome) => acked({
      t: 'decide',
      request_id: requestId,
      ...(typeof outcome === 'string' ? { decision: outcome } : { answers: outcome }),
    }),
    interrupt: () => acked({ t: 'interrupt' }),
    setMode: (mode) => acked({ t: 'mode', mode }),
    setModel: (model, effort) => acked({ t: 'model', model, ...(effort === undefined ? {} : { effort }) }),
    onAgent: (cb) => subscribe(agentL, cb, () => agent),
    onConnection: (cb) => subscribe(connL, cb, () => connection),
    onChat: (cb) => subscribe(chatL, cb),
    onChatReattach: (cb) => subscribe(reattachL, () => cb()),
    onChatError: (cb) => subscribe(chatErrorL, () => cb()),
    resumeChat(since) { if (isOpen()) send({ t: 'chat-resume', since }) },
    setChatSince(fn) { chatSince = fn },
    setPresence(active) {
      presence = active
      if (isOpen()) send({ t: 'presence', active })
    },
    close() {
      closed = true
      window.clearTimeout(retryTimer)
      const socket = ws
      ws = null
      settleAll()
      socket?.close()
    },
  }
}
