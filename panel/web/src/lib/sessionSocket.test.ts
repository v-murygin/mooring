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
  it('reconnects and asks for its stream again', () => {
    const socket = openSessionSocket('42', { chat: false })
    const conns: string[] = []
    socket.onConnection((c) => conns.push(c))
    const first = last()
    expect(first.url).toMatch(/\/ws\/session\/42$/)
    first.open()
    expect(first.sent[0]).toEqual({ t: 'streams', chat: false })
    expect(conns.at(-1)).toBe('open')

    first.drop()
    expect(conns.at(-1)).toBe('closed')
    expect(FakeWebSocket.instances).toHaveLength(1)
    vi.advanceTimersByTime(1500)
    expect(FakeWebSocket.instances).toHaveLength(2)
    const second = last()
    second.open()
    expect(second.sent[0]).toEqual({ t: 'streams', chat: false })
    socket.close()
  })

  it('sendPrompt is one acked frame that needs no claim', async () => {
    const socket = openSessionSocket('42', { chat: false })
    const ws = last()
    // Not open: refused at once, nothing goes out.
    await expect(socket.sendPrompt('hi')).resolves.toEqual({ ok: false, reason: 'not_connected' })
    expect(ws.sent).toHaveLength(0)

    ws.open()
    const pending = socket.sendPrompt('hi; $(rm -rf ~)\nthere')
    const frame = ws.sent.at(-1) as { ack: string }
    expect(frame).toEqual({ t: 'prompt', text: 'hi; $(rm -rf ~)\nthere', ack: expect.any(String) })
    let settled = false
    void pending.then(() => { settled = true })
    ws.push({ t: 'ack', ack: 'someone-else', ok: true })
    await vi.advanceTimersByTimeAsync(0)
    expect(settled).toBe(false)
    ws.push({ t: 'ack', ack: frame.ack, ok: true })
    await expect(pending).resolves.toEqual({ ok: true })
    socket.close()
  })

  it('every refusal reason of the relay reaches the caller', async () => {
    const socket = openSessionSocket('42', { chat: false })
    const ws = last()
    ws.open()
    for (const reason of ['stale', 'busy', 'too_long', 'bad_decision', 'not_mapped', 'offline']) {
      const pending = socket.sendPrompt('x')
      ws.push({ t: 'ack', ack: (ws.sent.at(-1) as { ack: string }).ack, ok: false, reason })
      await expect(pending).resolves.toEqual({ ok: false, reason })
    }
    socket.close()
  })

  it('decide sends a decision or a whole answer with the request id', async () => {
    const socket = openSessionSocket('42', { chat: false })
    const ws = last()
    ws.open()
    const allow = socket.decide('req-1', 'allow')
    const first = ws.sent.at(-1) as { ack: string }
    expect(first).toEqual({ t: 'decide', request_id: 'req-1', decision: 'allow', ack: expect.any(String) })
    ws.push({ t: 'ack', ack: first.ack, ok: true })
    await expect(allow).resolves.toEqual({ ok: true })

    const answers = socket.decide('req-2', { 'Which?': 'Blue, "teal"' })
    const second = ws.sent.at(-1) as { ack: string }
    expect(second).toEqual({
      t: 'decide', request_id: 'req-2', answers: { 'Which?': 'Blue, "teal"' }, ack: expect.any(String),
    })
    ws.push({ t: 'ack', ack: second.ack, ok: false, reason: 'stale' })
    await expect(answers).resolves.toEqual({ ok: false, reason: 'stale' })
    socket.close()
  })

  it('a prompt the agent queued behind the running turn says so', async () => {
    const socket = openSessionSocket('42', { chat: false })
    const ws = last()
    ws.open()
    const pending = socket.sendPrompt('next')
    ws.push({ t: 'ack', ack: (ws.sent.at(-1) as { ack: string }).ack, ok: true, queued: true })
    await expect(pending).resolves.toEqual({ ok: true, queued: true })
    socket.close()
  })

  it('a prompt that went into the running turn, and a change the next turn takes, say so', async () => {
    const socket = openSessionSocket('42', { chat: false })
    const ws = last()
    ws.open()
    const steered = socket.sendPrompt('also this')
    ws.push({ t: 'ack', ack: (ws.sent.at(-1) as { ack: string }).ack, ok: true, steered: true })
    await expect(steered).resolves.toEqual({ ok: true, steered: true })
    const late = socket.sendPrompt('late')
    ws.push({ t: 'ack', ack: (ws.sent.at(-1) as { ack: string }).ack, ok: true, steered: false })
    await expect(late).resolves.toEqual({ ok: true, steered: false })
    const mode = socket.setMode('ask')
    ws.push({ t: 'ack', ack: (ws.sent.at(-1) as { ack: string }).ack, ok: true, next_turn: true })
    await expect(mode).resolves.toEqual({ ok: true, next_turn: true })
    socket.close()
  })

  it('setModel carries an effort only when given', async () => {
    const socket = openSessionSocket('42', { chat: false })
    const ws = last()
    ws.open()
    void socket.setModel('gpt-5.5-codex', 'low')
    expect(ws.sent.at(-1)).toEqual({ t: 'model', model: 'gpt-5.5-codex', effort: 'low', ack: expect.any(String) })
    void socket.setModel('gpt-5.5-codex')
    expect(ws.sent.at(-1)).toEqual({ t: 'model', model: 'gpt-5.5-codex', ack: expect.any(String) })
    socket.close()
  })

  it('setMode and setModel are acked frames carrying their one value', async () => {
    const socket = openSessionSocket('42', { chat: false })
    const ws = last()
    ws.open()
    const mode = socket.setMode('plan')
    const modeFrame = ws.sent.at(-1) as { ack: string }
    expect(modeFrame).toEqual({ t: 'mode', mode: 'plan', ack: expect.any(String) })
    ws.push({ t: 'ack', ack: modeFrame.ack, ok: false, reason: 'forbidden' })
    await expect(mode).resolves.toEqual({ ok: false, reason: 'forbidden' })

    const model = socket.setModel('sonnet')
    const modelFrame = ws.sent.at(-1) as { ack: string }
    expect(modelFrame).toEqual({ t: 'model', model: 'sonnet', ack: expect.any(String) })
    ws.push({ t: 'ack', ack: modelFrame.ack, ok: true })
    await expect(model).resolves.toEqual({ ok: true })
    socket.close()
  })

  it('interrupt is an acked frame with no body', async () => {
    const socket = openSessionSocket('42', { chat: false })
    const ws = last()
    ws.open()
    const pending = socket.interrupt()
    const frame = ws.sent.at(-1) as { ack: string }
    expect(frame).toEqual({ t: 'interrupt', ack: expect.any(String) })
    ws.push({ t: 'ack', ack: frame.ack, ok: true })
    await expect(pending).resolves.toEqual({ ok: true })
    socket.close()
  })

  it('an ack that never comes, or a dropped socket, is not confirmed', async () => {
    const socket = openSessionSocket('42', { chat: false })
    const ws = last()
    ws.open()
    const silent = socket.sendPrompt('hi')
    await vi.advanceTimersByTimeAsync(10_000)
    await expect(silent).resolves.toEqual({ ok: false, reason: 'not_confirmed' })

    const dropped = socket.interrupt()
    ws.drop()
    await expect(dropped).resolves.toEqual({ ok: false, reason: 'not_confirmed' })
    socket.close()
  })

  it('an error frame from the relay is ignored: the socket stays open and the call is not confirmed', async () => {
    const socket = openSessionSocket('42', { chat: false })
    const ws = last()
    ws.open()
    const listener = vi.fn()
    socket.onConnection(listener)
    const asked = socket.sendPrompt('hi')
    listener.mockClear()
    ws.push({ t: 'error', reason: 'unknown_frame' })
    expect(listener).not.toHaveBeenCalled()
    await vi.advanceTimersByTimeAsync(10_000)
    await expect(asked).resolves.toEqual({ ok: false, reason: 'not_confirmed' })
    // The socket still answers what comes after.
    const next = socket.interrupt()
    const sent = ws.sent.at(-1) as { ack: string }
    ws.push({ t: 'ack', ack: sent.ack, ok: true })
    await expect(next).resolves.toEqual({ ok: true })
    socket.close()
  })

  it('has none of the terminal and keyboard calls', () => {
    const socket = openSessionSocket('42', { chat: false }) as unknown as Record<string, unknown>
    for (const gone of ['sendKeys', 'sendAnswerKeys', 'sendMessage', 'sendResize', 'claim',
      'release', 'onClaim', 'onTerminal']) {
      expect(socket[gone], gone).toBeUndefined()
    }
    ;(socket as { close(): void }).close()
  })

  it('two failed opens check Access', async () => {
    const socket = openSessionSocket('42', { chat: false })
    last().drop()
    expect(fetchJsonSpy).not.toHaveBeenCalled()
    vi.advanceTimersByTime(1500)
    last().drop()
    expect(fetchJsonSpy).toHaveBeenCalledOnce()
    expect(fetchJsonSpy).toHaveBeenCalledWith('/config')
    socket.close()
  })

  it('sends chat-resume with since after every open and on chat-reattach', () => {
    const socket = openSessionSocket('42', { chat: true })
    let since: Record<string, number> = {}
    socket.setChatSince(() => since)
    const frames: unknown[] = []
    socket.onChat((f) => frames.push(f))
    const ws = last()
    ws.open()
    expect(ws.sent).toEqual([
      { t: 'streams', chat: true },
      { t: 'chat-resume', since: {} },
    ])
    ws.push({ t: 'chat', items: [], since: { 'main:s1': 10 }, replay_done: true })
    expect(frames).toHaveLength(1)
    since = { 'main:s1': 10 }
    ws.push({ t: 'chat-reattach' })
    expect(ws.sent.at(-1)).toEqual({ t: 'chat-resume', since: { 'main:s1': 10 } })
    expect(ws.sent).toHaveLength(3)
    socket.close()
  })

  it('a chat-error reaches its listeners', () => {
    const socket = openSessionSocket('42', { chat: true })
    let refused = 0
    socket.onChatError(() => { refused += 1 })
    const ws = last()
    ws.open()
    ws.push({ t: 'chat-error', reason: 'bad_since' })
    expect(refused).toBe(1)
    socket.close()
  })

  it('chat-resume is {} before any since function and never sent without chat', () => {
    const plain = openSessionSocket('42', { chat: false })
    const ws = last()
    ws.open()
    ws.push({ t: 'chat-reattach' })
    expect(ws.sent).toEqual([{ t: 'streams', chat: false }])
    plain.close()

    const chat = openSessionSocket('42', { chat: true })
    last().open()
    expect(last().sent).toEqual([
      { t: 'streams', chat: true },
      { t: 'chat-resume', since: {} },
    ])
    chat.close()
  })

  it('socket drop then reconnect resumes with since', () => {
    const socket = openSessionSocket('42', { chat: true })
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
      { t: 'streams', chat: true },
      { t: 'chat-resume', since: { 'main:s1': 300, 'subagent:a1': 40 } },
    ])
    socket.close()
  })

  it('reports the agent being online or not', () => {
    const socket = openSessionSocket('42', { chat: false })
    const agent: boolean[] = []
    socket.onAgent((online) => agent.push(online))
    const ws = last()
    ws.open()
    ws.push({ t: 'agent', online: false })
    expect(agent).toEqual([false])
    socket.close()
    vi.advanceTimersByTime(60_000)
    expect(FakeWebSocket.instances).toHaveLength(1)
  })

  it('presence is sent while open and again on every open', () => {
    const socket = openSessionSocket('42', { chat: true })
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
      { t: 'streams', chat: true },
      { t: 'chat-resume', since: {} },
      { t: 'presence', active: false },
    ])
    socket.close()
  })
})
