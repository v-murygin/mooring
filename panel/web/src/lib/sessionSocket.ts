import { fetchJson } from '@/api/client'
import { sessionSocketUrl } from '@/api/sessions'

/** `taken`: another viewer holds the keyboard - it took it from this tab, or the
 *  relay refused this tab's claim because it is still typing. */
export type ClaimState = { writer: boolean; taken: boolean }
export type Connection = 'connecting' | 'open' | 'closed'
/** The agent's answer to one acked keys frame. `dialog_open`: a dialog is open,
 *  so guarded text was not typed; `not_sent`: refused, unanswered in 10 s, or the
 *  socket was not open - the keys may or may not have arrived. */
export type KeysResult = 'sent' | 'dialog_changed' | 'dialog_open' | 'not_sent'
/** The agent's answer to a mode switch (spec P2): `mode` is the mode on
 *  screen after it, in every outcome - the chip shows that, never the target
 *  (spike S7). `reason` is the agent's (`mode_unreachable`, `dialog_open`,
 *  `mode_unknown`, `forbidden`, `not_mapped`, `bad_target`) or
 *  `not_confirmed`: no answer in 10 s, the socket dropped, or it was not sent
 *  (not the writer, socket not open). */
export type ModeResult = { ok: boolean; mode: string | null; reason?: string }
/** A `chat` frame as the relay sends it; H4 builds the view on it. */
export type ChatFrame = { t: 'chat'; file: unknown; entries: unknown[] }

export interface SessionSocket {
  onTerminal(cb: (bytes: Uint8Array) => void): () => void
  /** Sends only while this connection holds the writer claim and the socket is open. */
  sendKeys(text: string): boolean
  /** One acked keys frame for an answer-button press: the agent types `keys`
   *  only while `expect` is on screen. */
  sendAnswerKeys(keys: string, expect: string): Promise<KeysResult>
  /** The message box: the text and Enter as ONE acked frame with
   *  `guard: "prompt"`, which the agent refuses while a dialog is open - Enter
   *  would confirm the dialog's highlighted default. */
  sendMessage(text: string): Promise<KeysResult>
  /** Switches the permission mode with Shift+Tab on the Mac (agent 0.4.0+),
   *  claim-gated like a keystroke. Resolves with the acked mode. */
  setMode(target: string): Promise<ModeResult>
  /** Claim-gated like a keystroke: the pane is shared. */
  sendResize(cols: number, rows: number): boolean
  /** Asks for the keyboard; true once the relay granted it to this connection. */
  claim(): Promise<boolean>
  release(): void
  onClaim(cb: (s: ClaimState) => void): () => void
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
  close(): void
}

const ACK_TIMEOUT_MS = 10_000
const NOT_CONFIRMED: ModeResult = { ok: false, mode: null, reason: 'not_confirmed' }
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
 *  With `chat`, the next frame is `chat-resume` from `setChatSince`'s offsets,
 *  so the chat goes on where it stood rather than from the start; the relay's
 *  `chat-reattach` (the agent lost its attachments) gets the same answer.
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
  const chatErrorL: Listeners<void> = new Set()
  const pending = new Map<string, { resolve: (v: KeysResult) => void; timer: number }>()
  const modes = new Map<string, { resolve: (v: ModeResult) => void; timer: number }>()
  // The relay answers every claim and release with one claim frame, in order;
  // each entry is the answer it waits for (`resolve` is gone once it timed out).
  const claimReplies: Array<{ release: boolean; resolve?: (granted: boolean) => void }> = []

  let ws: WebSocket | null = null
  let claim: ClaimState = { writer: false, taken: false }
  let agent: boolean | undefined
  let connection: Connection = 'connecting'
  let closed = false
  let opened = false
  let retries = 0
  let failedOpens = 0
  let retryTimer: number | undefined
  let chatSince: () => Record<string, number> = () => ({})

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

  function settle(ack: string, result: KeysResult) {
    const entry = pending.get(ack)
    if (!entry) return
    pending.delete(ack)
    window.clearTimeout(entry.timer)
    entry.resolve(result)
  }
  function settleMode(ack: string, result: ModeResult) {
    const entry = modes.get(ack)
    if (!entry) return
    modes.delete(ack)
    window.clearTimeout(entry.timer)
    entry.resolve(result)
  }
  const settleAll = () => {
    for (const ack of [...pending.keys()]) settle(ack, 'not_sent')
    for (const ack of [...modes.keys()]) settleMode(ack, NOT_CONFIRMED)
    for (const reply of claimReplies.splice(0)) reply.resolve?.(false)
  }

  function acked(frame: Record<string, unknown>): Promise<KeysResult> {
    if (!claim.writer || !isOpen()) return Promise.resolve('not_sent')
    const ack = crypto.randomUUID()
    return new Promise<KeysResult>((resolve) => {
      const timer = window.setTimeout(() => settle(ack, 'not_sent'), ACK_TIMEOUT_MS)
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
      case 'out':
        if (typeof frame.b64 === 'string') emit(terminal, decodeBytes(frame.b64))
        break
      case 'claim': {
        // The frame is the only truth about the claim: the relay can hand it to
        // another viewer without this tab asking anything. A `taken` notice
        // answers no request; any other claim frame answers the oldest one.
        const writer = frame.writer === true
        const reply = frame.taken === true ? undefined : claimReplies.shift()
        reply?.resolve?.(writer)
        setClaim({
          writer,
          taken: !writer && (frame.taken === true || (reply !== undefined && !reply.release)),
        })
        break
      }
      case 'agent':
        agent = frame.online === true
        emit(agentL, agent)
        break
      case 'ack':
        if (typeof frame.ack === 'string' && modes.has(frame.ack)) {
          settleMode(frame.ack, {
            ok: frame.ok === true,
            mode: typeof frame.mode === 'string' ? frame.mode : null,
            ...(typeof frame.reason === 'string' ? { reason: frame.reason } : {}),
          })
        } else if (typeof frame.ack === 'string') {
          settle(frame.ack, frame.ok === true ? 'sent'
            : frame.reason === 'dialog_changed' ? 'dialog_changed'
              : frame.reason === 'dialog_open' ? 'dialog_open' : 'not_sent')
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
      // The browser's resume is the only thing that attaches a chat: a new
      // socket has none until it says where it stands.
      if (streams.chat) socket.send(JSON.stringify({ t: 'chat-resume', since: chatSince() }))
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
    sendAnswerKeys: (keys, expect) => acked({ t: 'keys', text: keys, expect }),
    sendMessage: (text) => acked({ t: 'keys', text, enter: true, guard: 'prompt' }),
    setMode(target) {
      if (!claim.writer || !isOpen()) return Promise.resolve(NOT_CONFIRMED)
      const ack = crypto.randomUUID()
      return new Promise<ModeResult>((resolve) => {
        const timer = window.setTimeout(() => settleMode(ack, NOT_CONFIRMED), ACK_TIMEOUT_MS)
        modes.set(ack, { resolve, timer })
        send({ t: 'mode', target, ack })
      })
    },
    sendResize(cols, rows) {
      if (!claim.writer || !isOpen()) return false
      send({ t: 'resize', cols, rows })
      return true
    },
    claim() {
      if (!isOpen()) return Promise.resolve(false)
      return new Promise<boolean>((resolve) => {
        const reply: (typeof claimReplies)[number] = { release: false, resolve }
        claimReplies.push(reply)
        window.setTimeout(() => {
          if (!reply.resolve) return
          reply.resolve = undefined
          resolve(false)
        }, ACK_TIMEOUT_MS)
        send({ t: 'claim' })
      })
    },
    release() {
      if (!isOpen()) return
      claimReplies.push({ release: true })
      send({ t: 'release' })
    },
    onClaim: (cb) => subscribe(claimL, cb, () => claim),
    onAgent: (cb) => subscribe(agentL, cb, () => agent),
    onConnection: (cb) => subscribe(connL, cb, () => connection),
    onChat: (cb) => subscribe(chatL, cb),
    onChatReattach: (cb) => subscribe(reattachL, () => cb()),
    onChatError: (cb) => subscribe(chatErrorL, () => cb()),
    resumeChat(since) { if (isOpen()) send({ t: 'chat-resume', since }) },
    setChatSince(fn) { chatSince = fn },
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
