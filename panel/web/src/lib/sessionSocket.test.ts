import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'

const { fetchJsonSpy } = vi.hoisted(() => ({ fetchJsonSpy: vi.fn() }))
vi.mock('@/api/client', async (importOriginal) => ({
  ...(await importOriginal<typeof import('@/api/client')>()),
  fetchJson: fetchJsonSpy,
}))

import { openSessionSocket } from './sessionSocket'

/** A stand-in for the browser's WebSocket: it records what is sent and lets
 *  the test open, close and push frames by hand. */
class FakeWebSocket {
  static instances: FakeWebSocket[] = []
  static readonly CONNECTING = 0
  static readonly OPEN = 1
  static readonly CLOSING = 2
  static readonly CLOSED = 3
  readyState = FakeWebSocket.CONNECTING
  sent: unknown[] = []
  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onerror: (() => void) | null = null
  onmessage: ((ev: { data: string }) => void) | null = null
  constructor(readonly url: string) { FakeWebSocket.instances.push(this) }
  send(data: string) { this.sent.push(JSON.parse(data)) }
  close() { this.drop() }
  open() { this.readyState = FakeWebSocket.OPEN; this.onopen?.() }
  drop() {
    if (this.readyState === FakeWebSocket.CLOSED) return
    this.readyState = FakeWebSocket.CLOSED
    this.onclose?.()
  }
  push(frame: unknown) { this.onmessage?.({ data: JSON.stringify(frame) }) }
}

const last = () => FakeWebSocket.instances[FakeWebSocket.instances.length - 1]

beforeEach(() => {
  vi.useFakeTimers()
  vi.stubGlobal('WebSocket', FakeWebSocket)
  fetchJsonSpy.mockReset().mockResolvedValue({ install_command: 'x' })
})

afterEach(() => {
  vi.useRealTimers()
  vi.unstubAllGlobals()
  FakeWebSocket.instances = []
})

describe('openSessionSocket', () => {
  it('sessionSocket reconnects and asks for streams again', () => {
    const socket = openSessionSocket('42', { terminal: true, chat: false })
    const claims: { writer: boolean; taken: boolean }[] = []
    socket.onClaim((s) => claims.push(s))
    const first = last()
    expect(first.url).toMatch(/\/ws\/session\/42$/)
    first.open()
    expect(first.sent[0]).toEqual({ t: 'streams', terminal: true, chat: false })
    first.push({ t: 'claim', writer: true })
    expect(claims.at(-1)).toEqual({ writer: true, taken: false })

    first.drop()
    expect(claims.at(-1)).toEqual({ writer: false, taken: false })
    expect(FakeWebSocket.instances).toHaveLength(1)
    vi.advanceTimersByTime(1500)
    expect(FakeWebSocket.instances).toHaveLength(2)
    const second = last()
    second.open()
    expect(second.sent[0]).toEqual({ t: 'streams', terminal: true, chat: false })
    expect(socket.sendKeys('x')).toBe(false)
    socket.close()
  })

  it('sendKeys sends nothing without the claim', () => {
    const socket = openSessionSocket('42', { terminal: true, chat: false })
    const ws = last()
    ws.open()
    expect(socket.sendKeys('ls')).toBe(false)
    expect(ws.sent).toEqual([{ t: 'streams', terminal: true, chat: false }])
    ws.push({ t: 'claim', writer: true })
    expect(socket.sendKeys('ls')).toBe(true)
    expect(ws.sent.at(-1)).toEqual({ t: 'keys', text: 'ls' })
    ws.push({ t: 'claim', writer: false, taken: true })
    expect(socket.sendKeys('ls')).toBe(false)
    expect(ws.sent).toHaveLength(2)
    socket.close()
  })

  it('sendAnswerKeys resolves from its own ack', async () => {
    const socket = openSessionSocket('42', { terminal: true, chat: false })
    const ws = last()
    ws.open()
    // Without the claim: not sent at once, and nothing goes out.
    await expect(socket.sendAnswerKeys('1', 'Yes')).resolves.toBe('not_sent')
    expect(ws.sent).toHaveLength(1)

    ws.push({ t: 'claim', writer: true })
    const pending = socket.sendAnswerKeys('\x1b[B\r', 'Blue')
    const frame = ws.sent.at(-1) as { t: string; text: string; expect: string; ack: string }
    expect(frame).toEqual({ t: 'keys', text: '\x1b[B\r', expect: 'Blue', ack: expect.any(String) })
    let settled: string | null = null
    void pending.then((v) => { settled = v })
    ws.push({ t: 'ack', ack: 'someone-else', ok: true })
    await vi.advanceTimersByTimeAsync(0)
    expect(settled).toBeNull()
    ws.push({ t: 'ack', ack: frame.ack, ok: false, reason: 'dialog_changed' })
    await expect(pending).resolves.toBe('dialog_changed')

    const ok = socket.sendAnswerKeys('1', 'Yes')
    const okFrame = ws.sent.at(-1) as { ack: string }
    ws.push({ t: 'ack', ack: okFrame.ack, ok: true })
    await expect(ok).resolves.toBe('sent')

    const offline = socket.sendAnswerKeys('1', 'Yes')
    const offFrame = ws.sent.at(-1) as { ack: string }
    ws.push({ t: 'ack', ack: offFrame.ack, ok: false, reason: 'offline' })
    await expect(offline).resolves.toBe('not_sent')

    const silent = socket.sendAnswerKeys('1', 'Yes')
    await vi.advanceTimersByTimeAsync(10_000)
    await expect(silent).resolves.toBe('not_sent')

    const closed = socket.sendAnswerKeys('1', 'Yes')
    ws.drop()
    await expect(closed).resolves.toBe('not_sent')
    socket.close()
  })

  it('sendMessage is one guarded frame and reports a dialog the agent saw', async () => {
    const socket = openSessionSocket('42', { terminal: true, chat: false })
    const ws = last()
    ws.open()
    await expect(socket.sendMessage('hi')).resolves.toBe('not_sent')
    expect(ws.sent).toHaveLength(1)

    ws.push({ t: 'claim', writer: true })
    const refused = socket.sendMessage('hi; there')
    const frame = ws.sent.at(-1) as { ack: string }
    expect(frame).toEqual(
      { t: 'keys', text: 'hi; there', enter: true, guard: 'prompt', ack: expect.any(String) })
    ws.push({ t: 'ack', ack: frame.ack, ok: false, reason: 'dialog_open' })
    await expect(refused).resolves.toBe('dialog_open')

    const ok = socket.sendMessage('hi')
    ws.push({ t: 'ack', ack: (ws.sent.at(-1) as { ack: string }).ack, ok: true })
    await expect(ok).resolves.toBe('sent')
    socket.close()
  })

  it('claim resolves from the relay and a refused claim means another viewer has it', async () => {
    const socket = openSessionSocket('42', { terminal: true, chat: false })
    const claims: { writer: boolean; taken: boolean }[] = []
    socket.onClaim((c) => claims.push(c))
    const ws = last()
    await expect(socket.claim()).resolves.toBe(false)     // not open: nothing sent
    ws.open()

    const refused = socket.claim()
    expect(ws.sent.at(-1)).toEqual({ t: 'claim' })
    ws.push({ t: 'claim', writer: false })
    await expect(refused).resolves.toBe(false)
    expect(claims.at(-1)).toEqual({ writer: false, taken: true })

    const granted = socket.claim()
    // A `taken` notice answers no request; the claim waits for its own answer.
    ws.push({ t: 'claim', writer: false, taken: true })
    ws.push({ t: 'claim', writer: true })
    await expect(granted).resolves.toBe(true)
    expect(claims.at(-1)).toEqual({ writer: true, taken: false })

    // The answer to a release is not a refusal.
    socket.release()
    ws.push({ t: 'claim', writer: false })
    expect(claims.at(-1)).toEqual({ writer: false, taken: false })

    const silent = socket.claim()
    await vi.advanceTimersByTimeAsync(10_000)
    await expect(silent).resolves.toBe(false)
    const dropped = socket.claim()
    ws.drop()
    await expect(dropped).resolves.toBe(false)
    socket.close()
  })

  it('two failed opens check Access', async () => {
    const socket = openSessionSocket('42', { terminal: false, chat: false })
    last().drop()
    expect(fetchJsonSpy).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1500)
    last().drop()
    expect(fetchJsonSpy).toHaveBeenCalledOnce()
    expect(fetchJsonSpy).toHaveBeenCalledWith('/config')
    socket.close()
  })

  it('sends chat-resume with since after every open and on chat-reattach', () => {
    const socket = openSessionSocket('42', { terminal: false, chat: true })
    let since: Record<string, number> = {}
    socket.setChatSince(() => since)
    const frames: unknown[] = []
    socket.onChat((f) => frames.push(f))
    const ws = last()
    ws.open()
    expect(ws.sent).toEqual([
      { t: 'streams', terminal: false, chat: true },
      { t: 'chat-resume', since: {} },
    ])
    ws.push({ t: 'chat', file: { main: 's1' }, entries: [{ start: 0, end: 10, line: '{}' }] })
    expect(frames).toHaveLength(1)
    since = { 'main:s1': 10 }
    ws.push({ t: 'chat-reattach' })
    expect(ws.sent.at(-1)).toEqual({ t: 'chat-resume', since: { 'main:s1': 10 } })
    expect(ws.sent).toHaveLength(3)
    socket.close()
  })

  it('a chat-error reaches its listeners', () => {
    const socket = openSessionSocket('42', { terminal: false, chat: true })
    let refused = 0
    socket.onChatError(() => { refused += 1 })
    const ws = last()
    ws.open()
    ws.push({ t: 'chat-error', reason: 'bad_since' })
    expect(refused).toBe(1)
    socket.close()
  })

  it('chat-resume is {} before any since function and never sent without chat', () => {
    const plain = openSessionSocket('42', { terminal: true, chat: false })
    const ws = last()
    ws.open()
    ws.push({ t: 'chat-reattach' })
    expect(ws.sent).toEqual([{ t: 'streams', terminal: true, chat: false }])
    plain.close()

    const chat = openSessionSocket('42', { terminal: true, chat: true })
    last().open()
    expect(last().sent).toEqual([
      { t: 'streams', terminal: true, chat: true },
      { t: 'chat-resume', since: {} },
    ])
    chat.close()
  })

  it('socket drop then reconnect resumes with since', () => {
    const socket = openSessionSocket('42', { terminal: true, chat: true })
    let since: Record<string, number> = {}
    socket.setChatSince(() => since)
    const first = last()
    first.open()
    since = { 'main:s1': 300, 'subagent:a1': 40 }
    first.drop()
    vi.advanceTimersByTime(1500)
    const second = last()
    expect(second).not.toBe(first)
    second.open()
    expect(second.sent).toEqual([
      { t: 'streams', terminal: true, chat: true },
      { t: 'chat-resume', since: { 'main:s1': 300, 'subagent:a1': 40 } },
    ])
    socket.close()
  })

  it('reports the agent and carries terminal bytes', () => {
    const socket = openSessionSocket('42', { terminal: true, chat: false })
    const agent: boolean[] = []
    const bytes: Uint8Array[] = []
    socket.onAgent((online) => agent.push(online))
    const off = socket.onTerminal((b) => bytes.push(b))
    const ws = last()
    ws.open()
    ws.push({ t: 'agent', online: false })
    ws.push({ t: 'out', b64: btoa(String.fromCharCode(0xe2, 0x9c, 0x93)) })
    expect(agent).toEqual([false])
    expect(Array.from(bytes[0])).toEqual([0xe2, 0x9c, 0x93])
    off()
    ws.push({ t: 'out', b64: btoa('x') })
    expect(bytes).toHaveLength(1)
    socket.close()
    vi.advanceTimersByTime(60_000)
    expect(FakeWebSocket.instances).toHaveLength(1)
  })

  it('setMode sends a mode frame and resolves with the acked mode', async () => {
    const socket = openSessionSocket('42', { terminal: true, chat: false })
    const ws = last()
    ws.open()
    ws.push({ t: 'claim', writer: true })
    const result = socket.setMode('plan')
    const frame = ws.sent.at(-1) as { t: string; target: string; ack: string }
    expect(frame).toEqual({ t: 'mode', target: 'plan', ack: expect.any(String) })
    // The chip shows what the agent read on screen, not the target asked for.
    ws.push({ t: 'ack', ack: frame.ack, ok: true, mode: 'plan' })
    await expect(result).resolves.toEqual({ ok: true, mode: 'plan' })

    const refused = socket.setMode('bypassPermissions')
    const second = ws.sent.at(-1) as { ack: string }
    ws.push({ t: 'ack', ack: second.ack, ok: false, mode: 'plan', reason: 'mode_unreachable' })
    await expect(refused).resolves.toEqual({ ok: false, mode: 'plan', reason: 'mode_unreachable' })
    socket.close()
  })

  it('setMode times out as not confirmed', async () => {
    const socket = openSessionSocket('42', { terminal: true, chat: false })
    const ws = last()
    ws.open()
    // Without the claim nothing is sent.
    await expect(socket.setMode('plan')).resolves.toEqual({ ok: false, mode: null, reason: 'not_confirmed' })
    expect(ws.sent.some((f) => (f as { t: string }).t === 'mode')).toBe(false)

    ws.push({ t: 'claim', writer: true })
    const unanswered = socket.setMode('plan')
    vi.advanceTimersByTime(10_000)
    await expect(unanswered).resolves.toEqual({ ok: false, mode: null, reason: 'not_confirmed' })

    // A drop answers the open switch at once.
    ws.push({ t: 'claim', writer: true })
    const dropped = socket.setMode('auto')
    ws.drop()
    await expect(dropped).resolves.toEqual({ ok: false, mode: null, reason: 'not_confirmed' })
    socket.close()
  })

  it('presence is sent while open and again on every open, with no claim needed', () => {
    const socket = openSessionSocket('42', { terminal: false, chat: true })
    const first = last()
    socket.setPresence(true)                 // not open yet: remembered, not sent
    expect(first.sent).toEqual([])
    first.open()
    expect(first.sent.at(-1)).toEqual({ t: 'presence', active: true })
    socket.setPresence(false)
    expect(first.sent.at(-1)).toEqual({ t: 'presence', active: false })
    first.drop()
    vi.advanceTimersByTime(2_000)
    const second = last()
    expect(second).not.toBe(first)
    second.open()
    expect(second.sent).toEqual([
      { t: 'streams', terminal: false, chat: true },
      { t: 'chat-resume', since: {} },
      { t: 'presence', active: false },
    ])
    socket.close()
  })
})
