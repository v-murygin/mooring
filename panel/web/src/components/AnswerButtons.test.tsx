import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import type { SessionDetail } from '@/api/sessions'
import { deriveLive, LiveFactsContext } from '@/chat/derive'
import { REQUESTED } from '@/chat/__fixtures__/items'
import { ItemStore, type ItemUpdate } from '@/chat/items'
import { openSessionSocket } from '@/lib/sessionSocket'
import { AnswerButtons } from './AnswerButtons'

const log: string[] = []

class FakeWebSocket {
  static instances: FakeWebSocket[] = []
  static readonly OPEN = 1
  static readonly CLOSED = 3
  readyState = 0
  sent: Record<string, unknown>[] = []
  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onerror: (() => void) | null = null
  onmessage: ((ev: { data: string }) => void) | null = null
  constructor(readonly url: string) { FakeWebSocket.instances.push(this) }
  send(data: string) {
    const frame = JSON.parse(data)
    this.sent.push(frame)
    if (frame.t === 'decide') log.push('decide')
  }
  close() { this.readyState = 3; this.onclose?.() }
  open() { this.readyState = 1; this.onopen?.() }
  push(frame: unknown) { act(() => this.onmessage?.({ data: JSON.stringify(frame) })) }
}

const MARKER = {
  id: 7, kind: 'permission', request_id: 'req-9', tool_name: 'Bash',
  options: ['allow', 'allow_always', 'deny'], text: 'Run ls?',
}

function detail(): SessionDetail {
  return {
    session: {
      id: 42, machine_id: 2, machine_name: 'studio', online: true, account: 1, origin: 'platform',
      title: 'Fix it', cwd: '/Users/me/app', model: 'opus', effort: 'high', permission_mode: 'auto', agent: 'claude',
      state: 'needs_input', display_state: 'needs_input', needs_input_kind: 'permission',
      markers: [MARKER], generation: 3, meta: {}, created_at: '2026-11-20T10:00:00Z',
      last_activity_at: null, ended_at: null, end_reason: null, tmux_name: 'cs-42', report: null,
      report_status: null, report_attachments: null,
    },
    events: [],
    answer: {
      buttons: [{ decision: 'allow' }, { decision: 'allow_always' }, { decision: 'deny' }],
      reason: null,
    },
  }
}

type Reply = { status: number; body: unknown }
let answerReply: Reply
let reopenReply: unknown
const fetchMock = vi.fn()

function bodyOf(call: unknown[]) {
  return JSON.parse((call[1] as RequestInit).body as string)
}
const calls = (part: string) => fetchMock.mock.calls.filter(([url]) => String(url).includes(part))
const decides = (ws: FakeWebSocket) => ws.sent.filter((f) => f.t === 'decide')

beforeEach(() => {
  log.length = 0
  answerReply = { status: 200, body: { request_id: 'req-9', decision: 'allow' } }
  reopenReply = { reopened: true }
  fetchMock.mockReset().mockImplementation(async (url: string) => {
    if (url.endsWith('/reopen')) return new Response(JSON.stringify(reopenReply))
    log.push('answer')
    return new Response(JSON.stringify(answerReply.body), { status: answerReply.status })
  })
  vi.stubGlobal('fetch', fetchMock)
  vi.stubGlobal('WebSocket', FakeWebSocket)
})

afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  FakeWebSocket.instances = []
})

// The chat view's live facts for a store that holds `updates`.
function liveOf(updates: ItemUpdate[]) {
  const store = new ItemStore()
  store.apply(updates)
  return deriveLive(store, null)
}

function setup(updates: ItemUpdate[] = []) {
  const onAnswered = vi.fn()
  const socket = openSessionSocket('42', { chat: false })
  const ws = FakeWebSocket.instances[0]
  ws.open()
  const tree = (live: ReturnType<typeof liveOf>, d: SessionDetail) => (
    <LiveFactsContext.Provider value={live}>
      <AnswerButtons socket={socket} detail={d} onAnswered={onAnswered} />
    </LiveFactsContext.Provider>
  )
  const view = render(tree(liveOf(updates), detail()))
  return {
    ws,
    onAnswered,
    // The chat's items change under the same card, or a new question arrives.
    update: (next: ItemUpdate[], d: SessionDetail = detail()) => view.rerender(tree(liveOf(next), d)),
  }
}

// The tool or plan the marker's request 'req-9' is about, as the agent sends it.
const asked = (update: Record<string, unknown>) => ({ ...REQUESTED, request_id: 'req-9', ...update }) as ItemUpdate

async function lastDecide(ws: FakeWebSocket) {
  await waitFor(() => expect(decides(ws).length).toBeGreaterThan(0))
  return decides(ws).at(-1) as { ack: string }
}

describe('AnswerButtons', () => {
  it('offers the panel\'s own words for core\'s decisions', () => {
    setup()
    expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Allow', 'Always allow', 'Deny'])
  })

  it('Allow posts the decision, then decides with the returned request id', async () => {
    const { ws, onAnswered } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Allow' }))
    const frame = await lastDecide(ws)
    expect(bodyOf(calls('/answers')[0])).toEqual({ marker_id: 7, decision: 'allow', generation: 3 })
    expect(decides(ws)).toEqual([
      { t: 'decide', request_id: 'req-9', decision: 'allow', ack: expect.any(String) },
    ])
    expect(log).toEqual(['answer', 'decide'])
    ws.push({ t: 'ack', ack: frame.ack, ok: true })
    expect(await screen.findByText('Allow - sent')).toBeInTheDocument()
    expect(onAnswered).toHaveBeenCalled()
    expect(calls('/reopen')).toHaveLength(0)
  })

  it('decides with the decision core returned, not the one pressed', async () => {
    answerReply = { status: 200, body: { request_id: 'req-9', decision: 'allow_always' } }
    const { ws } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Always allow' }))
    await lastDecide(ws)
    expect(bodyOf(calls('/answers')[0]).decision).toBe('allow_always')
    expect(decides(ws)[0]).toMatchObject({ request_id: 'req-9', decision: 'allow_always' })
  })

  it('Deny posts deny', async () => {
    answerReply = { status: 200, body: { request_id: 'req-9', decision: 'deny' } }
    const { ws } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Deny' }))
    await lastDecide(ws)
    expect(bodyOf(calls('/answers')[0])).toEqual({ marker_id: 7, decision: 'deny', generation: 3 })
    expect(decides(ws)[0]).toMatchObject({ decision: 'deny' })
  })

  it('a stale ack reopens the question and says the agent is no longer waiting', async () => {
    const { ws } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Allow' }))
    const frame = await lastDecide(ws)
    ws.push({ t: 'ack', ack: frame.ack, ok: false, reason: 'stale' })
    expect(await screen.findByText('The agent no longer waits for this answer')).toBeInTheDocument()
    expect(calls('/reopen')).toHaveLength(1)
    expect(calls('/reopen')[0][0]).toBe('/_api/sessions/42/answers/7/reopen')
    expect(bodyOf(calls('/reopen')[0])).toEqual({ generation: 3 })
    expect(screen.getByRole('button', { name: 'Allow' })).not.toHaveAttribute('data-picked')
  })

  it('an unconfirmed send reopens the question to press again', async () => {
    const { ws } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Deny' }))
    const frame = await lastDecide(ws)
    ws.push({ t: 'ack', ack: frame.ack, ok: false, reason: 'busy' })
    expect(await screen.findByText('Not sent - press again')).toBeInTheDocument()
    expect(calls('/reopen')).toHaveLength(1)
  })

  it('an ack that never came is not confirmed, so the owner checks the chat first', async () => {
    const { ws } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Deny' }))
    const frame = await lastDecide(ws)
    ws.push({ t: 'ack', ack: frame.ack, ok: false, reason: 'not_confirmed' })
    expect(
      await screen.findByText('Not confirmed - check the chat, then press again'),
    ).toBeInTheDocument()
    expect(screen.queryByText('Not sent - press again')).toBeNull()
    expect(calls('/reopen')).toHaveLength(1)
  })

  it('an offline Mac is said so', async () => {
    const { ws } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Allow' }))
    const frame = await lastDecide(ws)
    ws.push({ t: 'ack', ack: frame.ack, ok: false, reason: 'offline' })
    expect(await screen.findByText(/the Mac is offline/)).toBeInTheDocument()
  })

  it('a question core could not reopen is gone, not to be pressed again', async () => {
    reopenReply = { reopened: false }
    const { ws } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Allow' }))
    const frame = await lastDecide(ws)
    ws.push({ t: 'ack', ack: frame.ack, ok: false, reason: 'stale' })
    expect(await screen.findByText('Not sent, and the question is gone')).toBeInTheDocument()
    expect(screen.queryByText('Not sent - press again')).toBeNull()
  })

  it('an unconfirmed send that core could not reopen says to check the chat, not "not sent"', async () => {
    reopenReply = { reopened: false }
    const { ws } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Allow' }))
    const frame = await lastDecide(ws)
    ws.push({ t: 'ack', ack: frame.ack, ok: false, reason: 'not_confirmed' })
    expect(await screen.findByText('Not confirmed - check the chat')).toBeInTheDocument()
    expect(screen.queryByText('Not sent, and the question is gone')).toBeNull()
  })

  it('a 409 from core shows the question is no longer open and sends nothing', async () => {
    answerReply = { status: 409, body: { detail: 'This question is no longer open' } }
    const { ws, onAnswered } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Allow' }))
    expect(await screen.findByText('This question is no longer open')).toBeInTheDocument()
    expect(decides(ws)).toHaveLength(0)
    expect(onAnswered).toHaveBeenCalled()
  })

  it('a double click answers once', async () => {
    const { ws } = setup()
    const allow = screen.getByRole('button', { name: 'Allow' })
    fireEvent.click(allow)
    fireEvent.click(allow)
    await lastDecide(ws)
    expect(screen.getByRole('button', { name: 'Deny' })).toBeDisabled()
    expect(calls('/answers')).toHaveLength(1)
    expect(decides(ws)).toHaveLength(1)
  })

  it('the pressed answer stays marked while the others dim', async () => {
    const { ws } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Deny' }))
    const deny = screen.getByRole('button', { name: 'Deny' })
    const allow = screen.getByRole('button', { name: 'Allow' })
    expect(deny).toHaveAttribute('data-picked')
    expect(deny.querySelector('svg')).not.toBeNull()
    expect(allow).not.toHaveAttribute('data-picked')
    expect(allow).toHaveClass('opacity-50')
    const frame = await lastDecide(ws)
    ws.push({ t: 'ack', ack: frame.ack, ok: true })
    expect(await screen.findByText('Deny - sent')).toBeInTheDocument()
    // Sent: the mark stays until the next question replaces this one.
    expect(screen.getByRole('button', { name: 'Deny' })).toHaveAttribute('data-picked')
    expect(screen.getByRole('button', { name: 'Allow' })).toHaveClass('opacity-50')
  })

  it('a press that did not go through takes the mark back', async () => {
    const { ws } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Allow' }))
    const frame = await lastDecide(ws)
    ws.push({ t: 'ack', ack: frame.ack, ok: false, reason: 'stale' })
    await screen.findByText('The agent no longer waits for this answer')
    expect(screen.getByRole('button', { name: 'Allow' })).not.toHaveAttribute('data-picked')
    expect(screen.getByRole('button', { name: 'Deny' })).not.toHaveClass('opacity-50')
  })

  it('the buttons are off while the Mac is offline', () => {
    const { ws } = setup()
    ws.push({ t: 'agent', online: false })
    expect(screen.getByRole('button', { name: 'Allow' })).toBeDisabled()
  })

  it('the card shows the command of its request', () => {
    setup([asked({ detail: { command: 'rm -rf build' }, title: 'rm -rf build' })])
    expect(screen.getByText('rm -rf build')).toBeInTheDocument()
    expect(screen.queryByText('Running...')).toBeNull()
  })

  it('the card shows the diff of an edit', () => {
    setup([asked({
      id: 'toolu_edit', name: 'Edit', tool_kind: 'edit', title: 'src/app.ts',
      detail: { path: 'src/app.ts', changes: [{ old: 'const a = 1', new: 'const a = 2' }] },
    })])
    expect(screen.getByTitle('src/app.ts')).toBeInTheDocument()
    expect(screen.getByText('const a = 1')).toBeInTheDocument()
    expect(screen.getByText('const a = 2')).toBeInTheDocument()
  })

  it('the card shows the plan', () => {
    setup([{
      op: 'started', id: 'toolu_plan', kind: 'plan', text: '## Steps\n\nSplit the **module**', request_id: 'req-9',
    }])
    expect(screen.getByRole('heading', { name: 'Steps' })).toBeInTheDocument()
    expect(screen.getByText('module')).toBeInTheDocument()
  })

  it('the card shows the title of any other tool', () => {
    setup([asked({ id: 'toolu_web', name: 'WebFetch', tool_kind: 'fetch', title: 'https://example.com/docs', detail: { url: 'https://example.com/docs' } })])
    expect(screen.getByText('https://example.com/docs')).toBeInTheDocument()
  })

  it('an edit with no diff to draw shows its title', () => {
    setup([asked({ id: 'toolu_edit', name: 'Edit', tool_kind: 'edit', title: 'src/app.ts', detail: undefined })])
    expect(screen.getByText('src/app.ts')).toBeInTheDocument()
  })

  it('the card without an item shows the tool name only', () => {
    // An external session, or a chat not open: no item carries the request.
    setup()
    expect(screen.queryByText('rm -rf build')).toBeNull()
    expect(document.querySelector('[data-request-details]')).toBeNull()
    expect(screen.getAllByRole('button').map((b) => b.textContent)).toEqual(['Allow', 'Always allow', 'Deny'])
  })

  it('the card ignores an item that carries another request', () => {
    setup([asked({ request_id: 'req-other', title: 'echo other', detail: { command: 'echo other' } })])
    expect(screen.queryByText('echo other')).toBeNull()
  })

  it('the details go once the item\'s request is cleared', () => {
    const { update } = setup([asked({})])
    expect(screen.getByText('rm -rf build')).toBeInTheDocument()
    update([asked({ request_id: null })])
    expect(screen.queryByText('rm -rf build')).toBeNull()
    expect(screen.getAllByRole('button')).toHaveLength(3)
  })

  it('a long command is clamped, and a new request starts clamped again', () => {
    const height = vi.spyOn(HTMLElement.prototype, 'scrollHeight', 'get').mockReturnValue(500)
    const client = vi.spyOn(HTMLElement.prototype, 'clientHeight', 'get').mockReturnValue(240)
    try {
      const { update } = setup([asked({ detail: { command: 'make ' + 'x'.repeat(2000) } })])
      fireEvent.click(screen.getByRole('button', { name: 'Show all' }))
      expect(screen.queryByRole('button', { name: 'Show all' })).toBeNull()
      const next = detail()
      next.session.markers = [{ ...MARKER, id: 8, request_id: 'req-10' }]
      update([asked({ request_id: 'req-10', detail: { command: 'make ' + 'y'.repeat(2000) } })], next)
      expect(screen.getByRole('button', { name: 'Show all' })).toBeInTheDocument()
    } finally {
      height.mockRestore()
      client.mockRestore()
    }
  })

  it('a marker without a request id shows no details', () => {
    const d = detail()
    d.session.markers = [{ ...MARKER, request_id: null }]
    const socket = openSessionSocket('42', { chat: false })
    render(
      <LiveFactsContext.Provider value={liveOf([asked({})])}>
        <AnswerButtons socket={socket} detail={d} onAnswered={() => {}} />
      </LiveFactsContext.Provider>,
    )
    expect(screen.queryByText('rm -rf build')).toBeNull()
  })
})
