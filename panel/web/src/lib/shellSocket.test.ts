import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

import { IN_MAX_UNITS, openShell, shellSocketUrl, type ShellState } from './shellSocket'

// A stand-in for the browser's WebSocket, narrow enough for what `shellSocket.ts` does with
// one: the open/close/message callbacks, `send` and `close`. The real wire is the panel's own
// test, so the frames here are the ones of the protocol reference's machine shell section.
class MockSocket {
  static instances: MockSocket[] = []
  static readonly CONNECTING = 0
  static readonly OPEN = 1
  static readonly CLOSING = 2
  static readonly CLOSED = 3

  readyState = MockSocket.CONNECTING
  sent: unknown[] = []
  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onerror: (() => void) | null = null
  onmessage: ((ev: { data: unknown }) => void) | null = null

  constructor(readonly url: string) {
    MockSocket.instances.push(this)
  }

  send(data: string) {
    this.sent.push(JSON.parse(data))
  }

  close() {
    if (this.readyState === MockSocket.CLOSED) return
    this.readyState = MockSocket.CLOSED
    this.onclose?.()
  }

  // Test-only: the handshake finished, and a frame from the panel.
  open() {
    this.readyState = MockSocket.OPEN
    this.onopen?.()
  }

  serverSends(frame: unknown) {
    this.onmessage?.({ data: JSON.stringify(frame) })
  }

  // Test-only: the network went away under the page.
  drop() {
    this.readyState = MockSocket.CLOSED
    this.onclose?.()
  }
}

beforeEach(() => {
  vi.stubGlobal('WebSocket', MockSocket)
})

afterEach(() => {
  vi.unstubAllGlobals()
  MockSocket.instances = []
})

const SIZE = { cols: 100, rows: 30 }

// A high surrogate with no low one after it, or a low one with no high one before it.
const LONE_SURROGATE = /[\ud800-\udbff](?![\udc00-\udfff])|(?<![\ud800-\udbff])[\udc00-\udfff]/

function opened() {
  const shell = openShell(7, SIZE)
  const ws = MockSocket.instances[0]
  const states: ShellState[] = []
  shell.onState((s) => states.push(s))
  const bytes: Uint8Array[] = []
  shell.onOutput((b) => bytes.push(b))
  ws.open()
  return { shell, ws, states, bytes }
}

describe('shellSocketUrl', () => {
  it("is the machine's shell socket, on the page's host", () => {
    expect(shellSocketUrl(7)).toBe(`ws://${window.location.host}/ws/shell/7`)
  })
})

describe('openShell', () => {
  it('connects to /ws/shell/<id> and sends open with the size as its first frame', () => {
    const { ws } = opened()
    expect(ws.url).toMatch(/\/ws\/shell\/7$/)
    expect(ws.sent).toEqual([{ t: 'open', cols: 100, rows: 30 }])
  })

  it('is connecting until the panel says opened', () => {
    const { ws, states } = opened()
    expect(states).toEqual([{ phase: 'connecting' }])
    ws.serverSends({ t: 'opened' })
    expect(states.at(-1)).toEqual({ phase: 'open' })
  })

  it('after opened, send gives an in frame and resize a resize frame', () => {
    const { shell, ws } = opened()
    ws.serverSends({ t: 'opened' })
    ws.sent.length = 0
    shell.send('ls\r')
    shell.resize(120, 40)
    expect(ws.sent).toEqual([
      { t: 'in', data: 'ls\r' },
      { t: 'resize', cols: 120, rows: 40 },
    ])
  })

  it('holds keys and resizes until the panel says opened, then sends the current size', () => {
    const shell = openShell(7, SIZE)
    const ws = MockSocket.instances[0]
    shell.send('x')
    // The size is kept, so the open frame already carries the terminal's latest.
    shell.resize(90, 20)
    expect(ws.sent).toEqual([])
    ws.open()
    shell.send('y')
    shell.resize(120, 40)
    shell.send('z')
    // Only the open frame so far: the shell is not attached, so nothing reaches it.
    expect(ws.sent).toEqual([{ t: 'open', cols: 90, rows: 20 }])
    ws.serverSends({ t: 'opened' })
    // Dropped keys stay dropped; the size the terminal has now follows the opened frame.
    expect(ws.sent).toEqual([
      { t: 'open', cols: 90, rows: 20 },
      { t: 'resize', cols: 120, rows: 40 },
    ])
    shell.send('ok')
    expect(ws.sent.at(-1)).toEqual({ t: 'in', data: 'ok' })
  })

  it('a 150k-character paste goes out as three in frames, in order, none over the limit', () => {
    const { shell, ws } = opened()
    ws.serverSends({ t: 'opened' })
    ws.sent.length = 0
    // Distinct pieces, so a reordered or overlapping split shows.
    const data = 'a'.repeat(IN_MAX_UNITS) + 'b'.repeat(IN_MAX_UNITS) + 'c'.repeat(150_000 - 2 * IN_MAX_UNITS)
    expect(data).toHaveLength(150_000)
    shell.send(data)
    const frames = ws.sent as Array<{ t: string; data: string }>
    expect(frames.map((f) => f.t)).toEqual(['in', 'in', 'in'])
    expect(frames.map((f) => f.data.length)).toEqual([IN_MAX_UNITS, IN_MAX_UNITS, 150_000 - 2 * IN_MAX_UNITS])
    expect(frames[0].data[0]).toBe('a')
    expect(frames[1].data[0]).toBe('b')
    expect(frames[2].data[0]).toBe('c')
    expect(frames.map((f) => f.data).join('')).toBe(data)
  })

  it('input of exactly the limit is one frame', () => {
    const { shell, ws } = opened()
    ws.serverSends({ t: 'opened' })
    ws.sent.length = 0
    shell.send('x'.repeat(IN_MAX_UNITS))
    expect(ws.sent).toHaveLength(1)
  })

  it('never splits a surrogate pair at a chunk boundary', () => {
    const { shell, ws } = opened()
    ws.serverSends({ t: 'opened' })
    ws.sent.length = 0
    // The emoji's two units straddle the boundary: unit 65535 and unit 65536.
    const pair = '\u{1F600}'
    const data = 'a'.repeat(IN_MAX_UNITS - 1) + pair + 'z'
    shell.send(data)
    const frames = (ws.sent as Array<{ data: string }>).map((f) => f.data)
    expect(frames).toEqual(['a'.repeat(IN_MAX_UNITS - 1), pair + 'z'])
    for (const f of frames) {
      expect(f.length).toBeLessThanOrEqual(IN_MAX_UNITS)
      expect(f).not.toMatch(LONE_SURROGATE)
    }
    expect(frames.join('')).toBe(data)
  })

  it('an empty send puts nothing on the wire', () => {
    const { shell, ws } = opened()
    ws.serverSends({ t: 'opened' })
    ws.sent.length = 0
    shell.send('')
    expect(ws.sent).toEqual([])
  })

  it('a large paste before opened is held like any key', () => {
    const shell = openShell(7, SIZE)
    const ws = MockSocket.instances[0]
    ws.open()
    shell.send('q'.repeat(150_000))
    expect(ws.sent).toEqual([{ t: 'open', cols: 100, rows: 30 }])
  })

  it('an error frame reaches onError with its reason, and the shell stays open', () => {
    const { shell, ws, states } = opened()
    ws.serverSends({ t: 'opened' })
    const seen: string[] = []
    const off = shell.onError((reason) => seen.push(reason))
    ws.serverSends({ t: 'error', reason: 'too_long' })
    ws.serverSends({ t: 'error' })
    expect(seen).toEqual(['too_long', 'bad_frame'])
    expect(states.at(-1)).toEqual({ phase: 'open' })
    off()
    ws.serverSends({ t: 'error', reason: 'too_long' })
    expect(seen).toHaveLength(2)
  })

  it('sends nothing after the shell closed', () => {
    const { shell, ws } = opened()
    ws.serverSends({ t: 'opened' })
    ws.serverSends({ t: 'closed', reason: 'exited' })
    ws.sent.length = 0
    shell.send('x')
    shell.resize(2, 2)
    expect(ws.sent).toEqual([])
  })

  it('close sends close, then closes the socket, even before opened', () => {
    const { shell, ws } = opened()
    shell.close()
    expect(ws.sent.at(-1)).toEqual({ t: 'close' })
    expect(ws.readyState).toBe(MockSocket.CLOSED)
  })

  it('detach closes the socket and sends nothing', () => {
    const { shell, ws, states } = opened()
    const before = ws.sent.length
    shell.detach()
    expect(ws.sent.length).toBe(before)
    expect(ws.readyState).toBe(MockSocket.CLOSED)
    // The page left: no state is reported for a socket nobody watches.
    expect(states).toEqual([{ phase: 'connecting' }])
  })

  it('detach before the handshake sends no open frame afterwards', () => {
    const shell = openShell(7, SIZE)
    const ws = MockSocket.instances[0]
    shell.detach()
    ws.open()
    expect(ws.sent).toEqual([])
  })

  it('close sends no close frame once the shell is closed, but still closes the socket', () => {
    const { shell, ws, states } = opened()
    ws.serverSends({ t: 'opened' })
    ws.serverSends({ t: 'closed', reason: 'taken' })
    shell.close()
    expect(ws.sent.filter((f) => (f as { t: string }).t === 'close')).toEqual([])
    expect(ws.readyState).toBe(MockSocket.CLOSED)
    expect(states.at(-1)).toEqual({ phase: 'closed', reason: 'taken' })
  })

  it('close and detach are safe to repeat', () => {
    const { shell, ws } = opened()
    shell.close()
    shell.close()
    shell.detach()
    expect(ws.sent.filter((f) => (f as { t: string }).t === 'close')).toHaveLength(1)
  })

  it('an out frame reaches onOutput as the decoded bytes', () => {
    const { ws, bytes } = opened()
    // "hi", an escape sequence and a byte above 0x7f, which is not text.
    ws.serverSends({ t: 'out', b64: btoa('hi\x1b[0m\xff') })
    expect(bytes).toHaveLength(1)
    expect(Array.from(bytes[0])).toEqual([0x68, 0x69, 0x1b, 0x5b, 0x30, 0x6d, 0xff])
  })

  it('an out frame with malformed base64 is ignored', () => {
    const { ws, states, bytes } = opened()
    expect(() => ws.serverSends({ t: 'out', b64: '***not base64***' })).not.toThrow()
    ws.serverSends({ t: 'out', b64: btoa('ok') })
    expect(bytes).toHaveLength(1)
    expect(Array.from(bytes[0])).toEqual([0x6f, 0x6b])
    expect(states).toEqual([{ phase: 'connecting' }])
  })

  it('a closed frame gives the closed state with its reason', () => {
    const { ws, states } = opened()
    ws.serverSends({ t: 'closed', reason: 'idle' })
    expect(states.at(-1)).toEqual({ phase: 'closed', reason: 'idle' })
  })

  it("the socket closing after a closed frame keeps the frame's reason", () => {
    const { ws, states } = opened()
    ws.serverSends({ t: 'closed', reason: 'taken' })
    ws.drop()
    expect(states.at(-1)).toEqual({ phase: 'closed', reason: 'taken' })
    expect(states.filter((s) => s.phase === 'closed')).toHaveLength(1)
  })

  it('a drop without a closed frame is offline, and nothing reconnects', () => {
    vi.useFakeTimers()
    try {
      const { ws, states } = opened()
      ws.drop()
      expect(states.at(-1)).toEqual({ phase: 'closed', reason: 'offline' })
      vi.advanceTimersByTime(120_000)
      expect(MockSocket.instances).toHaveLength(1)
    } finally {
      vi.useRealTimers()
    }
  })

  it('a socket that never opens is offline too', () => {
    const shell = openShell(7, SIZE)
    const states: ShellState[] = []
    shell.onState((s) => states.push(s))
    MockSocket.instances[0].drop()
    expect(states.at(-1)).toEqual({ phase: 'closed', reason: 'offline' })
  })

  it('a new listener is handed the current state at once', () => {
    const { shell, ws } = opened()
    ws.serverSends({ t: 'opened' })
    const seen: ShellState[] = []
    shell.onState((s) => seen.push(s))
    expect(seen).toEqual([{ phase: 'open' }])
  })

  it('ignores frames it does not know, and a malformed one', () => {
    const { ws, states, bytes } = opened()
    ws.serverSends({ t: 'wat' })
    ws.onmessage?.({ data: 'not json' })
    ws.serverSends({ t: 'out', b64: 5 })
    expect(states).toEqual([{ phase: 'connecting' }])
    expect(bytes).toEqual([])
  })
})
