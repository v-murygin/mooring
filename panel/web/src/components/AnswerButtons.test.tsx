import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import type { SessionDetail } from '@/api/sessions'
import { openSessionSocket } from '@/lib/sessionSocket'
import { AnswerButtons } from './AnswerButtons'

const log: string[] = []

class FakeWebSocket {
  static instances: FakeWebSocket[] = []
  static readonly OPEN = 1
  static readonly CLOSED = 3
  readyState = 0
  sent: Record<string, unknown>[] = []
  /** The relay's answer to a claim: granted, or held by another tab. */
  claimReply = true
  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onerror: (() => void) | null = null
  onmessage: ((ev: { data: string }) => void) | null = null
  constructor(readonly url: string) { FakeWebSocket.instances.push(this) }
  send(data: string) {
    const frame = JSON.parse(data)
    this.sent.push(frame)
    if (frame.t === 'keys') log.push('frame')
    if (frame.t === 'claim') {
      log.push('claim')
      setTimeout(() => this.push({ t: 'claim', writer: this.claimReply }), 0)
    }
  }
  close() { this.readyState = 3; this.onclose?.() }
  open() { this.readyState = 1; this.onopen?.() }
  push(frame: unknown) { act(() => this.onmessage?.({ data: JSON.stringify(frame) })) }
}

const MARKER = { id: 7, kind: 'question', options: ['Red', 'Blue'], text: 'Which colour?' }

function detail(): SessionDetail {
  return {
    session: {
      id: 42, machine_id: 2, machine_name: 'studio', online: true, account: 1, origin: 'platform',
      title: 'Fix it', cwd: '/Users/me/app', model: 'opus', effort: 'high', permission_mode: 'auto',
      state: 'needs_input', display_state: 'needs_input', needs_input_kind: 'question',
      markers: [MARKER], generation: 3, meta: {}, created_at: '2026-11-20T10:00:00Z',
      last_activity_at: null, ended_at: null, end_reason: null, tmux_name: 'cs-42', report: null,
      report_status: null, report_attachments: null,
    },
    events: [],
    answer: {
      buttons: [
        { choice: '0', label: 'Red' },
        { choice: '1', label: 'Blue' },
        { choice: 'other', label: 'Other...' },
      ],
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
const keysSent = (ws: FakeWebSocket) => ws.sent.filter((f) => f.t === 'keys')

beforeEach(() => {
  log.length = 0
  answerReply = { status: 200, body: { keys: '\x1b[B\r', expect: 'Blue' } }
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

function setup({ claimed = true, claimReply = true } = {}) {
  const onAnswered = vi.fn()
  const socket = openSessionSocket('42', { terminal: true, chat: false })
  const ws = FakeWebSocket.instances[0]
  ws.claimReply = claimReply
  ws.open()
  if (claimed) ws.push({ t: 'claim', writer: true })
  render(<AnswerButtons socket={socket} detail={detail()} onAnswered={onAnswered} />)
  return { ws, onAnswered }
}

async function lastKeysFrame(ws: FakeWebSocket) {
  await waitFor(() => expect(keysSent(ws).length).toBeGreaterThan(0))
  return keysSent(ws).at(-1) as { ack: string }
}

describe('AnswerButtons', () => {
  it('AnswerButtons consume then send the returned keys', async () => {
    const { ws, onAnswered } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Blue' }))
    const frame = await lastKeysFrame(ws)
    expect(bodyOf(calls('/answers')[0])).toEqual({ marker_id: 7, choice: '1', generation: 3 })
    expect(keysSent(ws)).toEqual([
      { t: 'keys', text: '\x1b[B\r', expect: 'Blue', ack: expect.any(String) },
    ])
    expect(log).toEqual(['claim', 'answer', 'frame'])
    ws.push({ t: 'ack', ack: frame.ack, ok: true })
    expect(await screen.findByText('Blue - sent')).toBeInTheDocument()
    expect(onAnswered).toHaveBeenCalled()
    expect(calls('/reopen')).toHaveLength(0)
  })

  it('a stale answer shows the question is no longer open', async () => {
    answerReply = { status: 409, body: { detail: 'This question is no longer open' } }
    const { ws, onAnswered } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Red' }))
    expect(await screen.findByText('This question is no longer open')).toBeInTheDocument()
    expect(keysSent(ws)).toHaveLength(0)
    expect(onAnswered).toHaveBeenCalled()
  })

  it('a double click answers once', async () => {
    const { ws } = setup()
    const red = screen.getByRole('button', { name: 'Red' })
    fireEvent.click(red)
    fireEvent.click(red)
    await lastKeysFrame(ws)
    expect(screen.getByRole('button', { name: 'Blue' })).toBeDisabled()
    expect(calls('/answers')).toHaveLength(1)
    expect(keysSent(ws)).toHaveLength(1)
  })

  it('Other asks for text, then sends the selection keys, the text and Enter', async () => {
    answerReply = { status: 200, body: { keys: '3', expect: 'Type something' } }
    const { ws } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Other...' }))
    expect(calls('/answers')).toHaveLength(0)
    fireEvent.change(screen.getByLabelText('Your answer'), { target: { value: 'Green' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send answer' }))
    const frame = await lastKeysFrame(ws)
    expect(bodyOf(calls('/answers')[0])).toEqual(
      { marker_id: 7, choice: 'other', generation: 3, text: 'Green' })
    // The text waits for the agent's ok.
    expect(keysSent(ws)).toHaveLength(1)
    ws.push({ t: 'ack', ack: frame.ack, ok: true })
    await waitFor(() => expect(keysSent(ws)).toHaveLength(3))
    expect(keysSent(ws)).toEqual([
      { t: 'keys', text: '3', expect: 'Type something', ack: frame.ack },
      { t: 'keys', text: 'Green' },
      { t: 'keys', text: '\r' },
    ])
  })

  it('a press takes the free keyboard before it consumes the question', async () => {
    const { ws } = setup({ claimed: false })
    fireEvent.click(screen.getByRole('button', { name: 'Red' }))
    const frame = await lastKeysFrame(ws)
    expect(log).toEqual(['claim', 'answer', 'frame'])
    ws.push({ t: 'ack', ack: frame.ack, ok: true })
    expect(await screen.findByText('Red - sent')).toBeInTheDocument()
  })

  it('while another tab types a press is refused and nothing is consumed', async () => {
    const { ws } = setup({ claimed: false, claimReply: false })
    fireEvent.click(screen.getByRole('button', { name: 'Red' }))
    expect(await screen.findByText('Another tab is typing')).toBeInTheDocument()
    await waitFor(() => expect(screen.getByRole('button', { name: 'Blue' })).toBeEnabled())
    expect(calls('/answers')).toHaveLength(0)
    expect(keysSent(ws)).toHaveLength(0)

    // The keyboard comes back to this tab: the note goes.
    ws.push({ t: 'claim', writer: true })
    expect(screen.getByRole('button', { name: 'Blue' })).toBeEnabled()
    expect(screen.queryByText('Another tab is typing')).toBeNull()
  })

  it('a stale taken flag never blocks a press: the press claims first', async () => {
    const { ws } = setup({ claimed: false })
    ws.push({ t: 'claim', writer: false, taken: true })   // the other tab has since gone
    expect(screen.getByText('Another tab is typing')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Red' })).toBeEnabled()
    fireEvent.click(screen.getByRole('button', { name: 'Red' }))
    const frame = await lastKeysFrame(ws)
    expect(log).toEqual(['claim', 'answer', 'frame'])
    ws.push({ t: 'ack', ack: frame.ack, ok: true })
    expect(await screen.findByText('Red - sent')).toBeInTheDocument()
    expect(screen.queryByText('Another tab is typing')).toBeNull()
  })

  it('an unconfirmed send reopens the question to press again', async () => {
    const { ws } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Red' }))
    const frame = await lastKeysFrame(ws)
    ws.push({ t: 'ack', ack: frame.ack, ok: false, reason: 'offline' })
    expect(await screen.findByText('Not sent - press again')).toBeInTheDocument()
    expect(calls('/reopen')).toHaveLength(1)
    expect(calls('/reopen')[0][0]).toBe('/_api/sessions/42/answers/7/reopen')
    expect(bodyOf(calls('/reopen')[0])).toEqual({ generation: 3 })
  })

  it('a question core could not reopen is gone, not to be pressed again', async () => {
    reopenReply = { reopened: false }
    const { ws } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Red' }))
    const frame = await lastKeysFrame(ws)
    ws.push({ t: 'ack', ack: frame.ack, ok: false, reason: 'offline' })
    expect(await screen.findByText('Not sent, and the question is gone - answer in the terminal'))
      .toBeInTheDocument()
    expect(screen.queryByText('Not sent - press again')).toBeNull()
  })

  it('a changed dialog is not typed and reopens the question', async () => {
    answerReply = { status: 200, body: { keys: '3', expect: 'Type something' } }
    const { ws } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Other...' }))
    fireEvent.change(screen.getByLabelText('Your answer'), { target: { value: 'Green' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send answer' }))
    const frame = await lastKeysFrame(ws)
    ws.push({ t: 'ack', ack: frame.ack, ok: false, reason: 'dialog_changed' })
    expect(await screen.findByText('The dialog on screen changed - answer in the terminal'))
      .toBeInTheDocument()
    expect(calls('/reopen')).toHaveLength(1)
    expect(bodyOf(calls('/reopen')[0])).toEqual({ generation: 3 })
    expect(keysSent(ws)).toHaveLength(1)
  })

  it('the pressed answer stays marked while the others dim', async () => {
    const { ws } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Blue' }))
    const blue = screen.getByRole('button', { name: 'Blue' })
    const red = screen.getByRole('button', { name: 'Red' })
    expect(blue).toHaveAttribute('data-picked')
    expect(blue.querySelector('svg')).not.toBeNull()
    expect(red).not.toHaveAttribute('data-picked')
    expect(red).toHaveClass('opacity-50')
    const frame = await lastKeysFrame(ws)
    ws.push({ t: 'ack', ack: frame.ack, ok: true })
    expect(await screen.findByText('Blue - sent')).toBeInTheDocument()
    // Sent: the mark stays until the next question replaces this one.
    expect(screen.getByRole('button', { name: 'Blue' })).toHaveAttribute('data-picked')
    expect(screen.getByRole('button', { name: 'Red' })).toHaveClass('opacity-50')
  })

  it('a press that did not go through takes the mark back', async () => {
    reopenReply = { reopened: true }
    const { ws } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Red' }))
    const frame = await lastKeysFrame(ws)
    ws.push({ t: 'ack', ack: frame.ack, ok: false, reason: 'offline' })
    expect(await screen.findByText('Not sent - press again')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Red' })).not.toHaveAttribute('data-picked')
    expect(screen.getByRole('button', { name: 'Blue' })).not.toHaveClass('opacity-50')
  })
})
