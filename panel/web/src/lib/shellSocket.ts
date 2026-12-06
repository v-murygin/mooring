import { socketUrl } from '@/api/client'

export type ShellState =
  | { phase: 'connecting' }
  | { phase: 'open' }
  | { phase: 'closed'; reason: string }

export interface ShellSocket {
  /** The owner's keys, as typed. Dropped until the panel says `opened`: a shell that is not
   *  attached yet gets no keystroke. Input over `IN_MAX_UNITS` goes out as several `in` frames
   *  in order. */
  send(data: string): void
  /** Held until `opened`, then the latest size is sent once. */
  resize(cols: number, rows: number): void
  /** Kills the machine's shell now: `close`, then the socket closes. */
  close(): void
  /** The page leaves: the socket closes with no `close`, so the Mac keeps the shell for its
   *  grace and a new open reattaches. */
  detach(): void
  onOutput(cb: (bytes: Uint8Array) => void): () => void
  /** The panel refused a frame: `error {reason}`, e.g. `too_long` or `bad_frame`. */
  onError(cb: (reason: string) => void): () => void
  /** A new listener is handed the current state at once. */
  onState(cb: (s: ShellState) => void): () => void
}

/** The most UTF-16 units one `in` frame carries. The panel's limit (64 Ki) counts code points,
 *  and a chunk of this many units is never more code points than units. */
export const IN_MAX_UNITS = 64 * 1024

/** `data` in pieces of at most `IN_MAX_UNITS`, a surrogate pair never split between two. */
function chunks(data: string): string[] {
  const out: string[] = []
  let start = 0
  while (start < data.length) {
    let end = Math.min(start + IN_MAX_UNITS, data.length)
    // A high surrogate last in the piece belongs with the low one that follows it.
    if (end < data.length) {
      const last = data.charCodeAt(end - 1)
      if (last >= 0xd800 && last <= 0xdbff) end -= 1
    }
    out.push(data.slice(start, end))
    start = end
  }
  return out
}

export const shellSocketUrl = (machineId: number) => socketUrl(`/ws/shell/${machineId}`)

function decode(b64: string): Uint8Array {
  const raw = atob(b64)
  const out = new Uint8Array(raw.length)
  for (let i = 0; i < raw.length; i += 1) out[i] = raw.charCodeAt(i)
  return out
}

/** One browser connection to `/ws/shell/<machine id>`: one open, one shell view.
 *
 *  It never reconnects: a socket that drops without a `closed` frame is `closed` with the
 *  reason `offline`, and the page opens a new one when the owner asks, which is a new trace
 *  on the Mac. Output and keys are only passed along; nothing is kept. */
export function openShell(machineId: number, first: { cols: number; rows: number }): ShellSocket {
  // The size the terminal has now: the open's, then each resize. Sent again on `opened`.
  const size = { ...first }
  const outputL = new Set<(bytes: Uint8Array) => void>()
  const stateL = new Set<(s: ShellState) => void>()
  const errorL = new Set<(reason: string) => void>()
  let state: ShellState = { phase: 'connecting' }
  // Set once the page ended the socket (`close`, `detach`): nothing more is sent or reported.
  let done = false

  const ws = new WebSocket(shellSocketUrl(machineId))
  const send = (frame: unknown) => {
    if (!done && ws.readyState === WebSocket.OPEN) ws.send(JSON.stringify(frame))
  }

  const setState = (next: ShellState) => {
    state = next
    for (const cb of [...stateL]) cb(state)
  }
  const finish = (reason: string) => {
    if (state.phase !== 'closed') setState({ phase: 'closed', reason })
  }

  ws.onopen = () => send({ t: 'open', cols: size.cols, rows: size.rows })
  ws.onmessage = (event) => {
    if (done || typeof event.data !== 'string') return
    let frame: Record<string, unknown>
    try {
      const parsed: unknown = JSON.parse(event.data)
      if (!parsed || typeof parsed !== 'object') return
      frame = parsed as Record<string, unknown>
    } catch {
      return
    }
    if (frame.t === 'opened') {
      if (state.phase !== 'connecting') return
      setState({ phase: 'open' })
      send({ t: 'resize', cols: size.cols, rows: size.rows })
    } else if (frame.t === 'out' && typeof frame.b64 === 'string') {
      let bytes: Uint8Array
      try {
        bytes = decode(frame.b64)
      } catch {
        return
      }
      for (const cb of [...outputL]) cb(bytes)
    } else if (frame.t === 'closed') {
      finish(typeof frame.reason === 'string' ? frame.reason : 'closed')
    } else if (frame.t === 'error') {
      const reason = typeof frame.reason === 'string' ? frame.reason : 'bad_frame'
      for (const cb of [...errorL]) cb(reason)
    }
  }
  ws.onclose = () => {
    if (!done) finish('offline')
  }

  return {
    send(data) {
      if (state.phase !== 'open') return
      for (const piece of chunks(data)) send({ t: 'in', data: piece })
    },
    resize(cols, rows) {
      size.cols = cols
      size.rows = rows
      if (state.phase === 'open') send({ t: 'resize', cols, rows })
    },
    close() {
      if (done) return
      // A shell that already closed (`taken`, `exited`) has nothing left to kill, and a
      // `close` now could end a shell another tab took over.
      if (state.phase !== 'closed') send({ t: 'close' })
      finish('closed')
      done = true
      ws.close()
    },
    detach() {
      if (done) return
      done = true
      ws.close()
    },
    onOutput(cb) {
      outputL.add(cb)
      return () => { outputL.delete(cb) }
    },
    onError(cb) {
      errorL.add(cb)
      return () => { errorL.delete(cb) }
    },
    onState(cb) {
      stateL.add(cb)
      cb(state)
      return () => { stateL.delete(cb) }
    },
  }
}
