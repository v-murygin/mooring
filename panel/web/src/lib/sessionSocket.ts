import { fetchJson } from '@/api/client'
import { sessionSocketUrl } from '@/api/sessions'

export type ClaimState = { writer: boolean; taken: boolean }
export type Connection = 'connecting' | 'open' | 'closed'
export type AnswerSend = 'sent' | 'dialog_changed' | 'not_sent'
/** A `chat` frame as the relay sends it; H4 builds the view on it. */
export type ChatFrame = { t: 'chat'; file: unknown; entries: unknown[] }

export interface SessionSocket {
  onTerminal(cb: (bytes: Uint8Array) => void): () => void
  /** Sends only while this connection holds the writer claim and the socket is open. */
  sendKeys(text: string): boolean
  /** One acked keys frame for an answer-button press: the agent types `keys`
   *  only while `expect` is on screen. */
  sendAnswerKeys(keys: string, expect: string): Promise<AnswerSend>
  /** Claim-gated like a keystroke: the pane is shared. */
  sendResize(cols: number, rows: number): boolean
  claim(): void
  release(): void
  onClaim(cb: (s: ClaimState) => void): () => void
  onAgent(cb: (online: boolean) => void): () => void
  onConnection(cb: (c: Connection) => void): () => void
  onChat(cb: (frame: ChatFrame) => void): () => void
  onChatReattach(cb: () => void): () => void
  resumeChat(since: Record<string, number>): void
  close(): void
}

const ACK_TIMEOUT_MS = 10_000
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
 *  It reconnects, and the screen says so: `onConnection` reports `closed` the
 *  moment a socket drops, so a dead channel never reads as a quiet session -
 *  the Terminal draws it. Each new socket asks for its streams again as its
 *  first frame, and the writer claim starts over as not held: the relay ties
 *  a claim to one connection, so a reconnect has none until it claims again.
 *
 *  Two drops in a row with no open between them ask `/_api/config` once: an
 *  expired Cloudflare Access session refuses the socket with nothing a
 *  browser can read, and `fetchJson` reloads the page when Access answers.
 *
 *  The on* calls hand a new listener the current claim, agent and connection
 *  state at once, so a component mounted after the frames arrived starts
 *  from the truth rather than from a default. */
export function openSessionSocket(
  sessionId: string,
  streams: { terminal: boolean; chat: boolean },
): SessionSocket {
  const terminal: Listeners<Uint8Array> = new Set()
  const claimL: Listeners<ClaimState> = new Set()
  const agentL: Listeners<boolean> = new Set()
  const connL: Listeners<Connection> = new Set()
  const chatL: Listeners<ChatFrame> = new Set()
  const reattachL: Listeners<void> = new Set()
  const pending = new Map<string, { resolve: (v: AnswerSend) => void; timer: number }>()

  let ws: WebSocket | null = null
  let claim: ClaimState = { writer: false, taken: false }
  let agent: boolean | undefined
  let connection: Connection = 'connecting'
  let closed = false
  let opened = false
  let retries = 0
  let failedOpens = 0
  let retryTimer: number | undefined

  const setClaim = (next: ClaimState) => {
    claim = next
    emit(claimL, claim)
  }
  const setConnection = (next: Connection) => {
    connection = next
    emit(connL, connection)
  }
  const isOpen = () => ws !== null && ws.readyState === WebSocket.OPEN
  const send = (frame: unknown) => ws?.send(JSON.stringify(frame))

  function settle(ack: string, result: AnswerSend) {
    const entry = pending.get(ack)
    if (!entry) return
    pending.delete(ack)
    window.clearTimeout(entry.timer)
    entry.resolve(result)
  }
  const settleAll = () => { for (const ack of [...pending.keys()]) settle(ack, 'not_sent') }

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
      case 'out':
        if (typeof frame.b64 === 'string') emit(terminal, decodeBytes(frame.b64))
        break
      case 'claim':
        // The frame is the only truth about the claim: the relay can hand it to
        // another viewer without this tab asking anything.
        setClaim({ writer: frame.writer === true, taken: frame.writer !== true && frame.taken === true })
        break
      case 'agent':
        agent = frame.online === true
        emit(agentL, agent)
        break
      case 'ack':
        if (typeof frame.ack === 'string') {
          settle(frame.ack, frame.ok === true ? 'sent'
            : frame.reason === 'dialog_changed' ? 'dialog_changed' : 'not_sent')
        }
        break
      case 'chat':
        emit(chatL, frame as unknown as ChatFrame)
        break
      case 'chat-reattach':
        emit(reattachL, undefined)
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
      socket.send(JSON.stringify({ t: 'streams', terminal: streams.terminal, chat: streams.chat }))
      setConnection('open')
    }
    socket.onmessage = (event) => onFrame(event.data)
    socket.onclose = () => {
      if (ws !== socket) return
      ws = null
      settleAll()
      if (claim.writer || claim.taken) setClaim({ writer: false, taken: false })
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
    onTerminal: (cb) => subscribe(terminal, cb),
    sendKeys(text) {
      if (!claim.writer || !isOpen()) return false
      send({ t: 'keys', text })
      return true
    },
    sendAnswerKeys(keys, expect) {
      if (!claim.writer || !isOpen()) return Promise.resolve('not_sent')
      const ack = crypto.randomUUID()
      return new Promise<AnswerSend>((resolve) => {
        const timer = window.setTimeout(() => settle(ack, 'not_sent'), ACK_TIMEOUT_MS)
        pending.set(ack, { resolve, timer })
        send({ t: 'keys', text: keys, expect, ack })
      })
    },
    sendResize(cols, rows) {
      if (!claim.writer || !isOpen()) return false
      send({ t: 'resize', cols, rows })
      return true
    },
    claim() { if (isOpen()) send({ t: 'claim' }) },
    release() { if (isOpen()) send({ t: 'release' }) },
    onClaim: (cb) => subscribe(claimL, cb, () => claim),
    onAgent: (cb) => subscribe(agentL, cb, () => agent),
    onConnection: (cb) => subscribe(connL, cb, () => connection),
    onChat: (cb) => subscribe(chatL, cb),
    onChatReattach: (cb) => subscribe(reattachL, () => cb()),
    resumeChat(since) { if (isOpen()) send({ t: 'chat-resume', since }) },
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

/** Raw bytes, not a JS string of them: the pane bytes can be any encoding a
 *  build or a test happened to print, and `atob` alone would hand xterm a
 *  string where each character is one byte rather than one codepoint.
 *  `term.write` takes a `Uint8Array` and runs its own UTF-8 decoder over it -
 *  the same decode a real terminal does - so multi-byte output round-trips
 *  instead of coming out as mojibake. */
function decodeBytes(b64: string): Uint8Array {
  const binary = atob(b64)
  const bytes = new Uint8Array(binary.length)
  for (let i = 0; i < binary.length; i++) bytes[i] = binary.charCodeAt(i)
  return bytes
}
