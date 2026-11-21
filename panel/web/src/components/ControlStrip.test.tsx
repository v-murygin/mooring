import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen } from '@testing-library/react'

import type { SessionDetail } from '@/api/sessions'
import { openSessionSocket } from '@/lib/sessionSocket'
import { ControlStrip } from './ControlStrip'

class FakeWebSocket {
  static instances: FakeWebSocket[] = []
  static readonly OPEN = 1
  static readonly CLOSED = 3
  readyState = 0
  sent: unknown[] = []
  onopen: (() => void) | null = null
  onclose: (() => void) | null = null
  onerror: (() => void) | null = null
  onmessage: ((ev: { data: string }) => void) | null = null
  constructor(readonly url: string) { FakeWebSocket.instances.push(this) }
  send(data: string) { this.sent.push(JSON.parse(data)) }
  close() { this.readyState = 3; this.onclose?.() }
  open() { this.readyState = 1; this.onopen?.() }
  push(frame: unknown) { act(() => this.onmessage?.({ data: JSON.stringify(frame) })) }
}

function detail(over: Partial<SessionDetail['session']> = {}, answer = { buttons: [], reason: null } as SessionDetail['answer']): SessionDetail {
  return {
    session: {
      id: 42, machine_id: 2, machine_name: 'studio', online: true, account: 1, origin: 'platform',
      title: 'Fix it', cwd: '/Users/me/app', model: 'opus', effort: 'high', permission_mode: 'auto',
      state: 'running', display_state: 'running', needs_input_kind: null, markers: [],
      generation: 3, meta: {}, created_at: '2026-11-20T10:00:00Z', last_activity_at: null,
      ended_at: null, end_reason: null, tmux_name: 'cs-42', report: null, report_status: null,
      report_attachments: null, ...over,
    },
    events: [],
    answer,
  }
}

const keysSent = (ws: FakeWebSocket) => ws.sent.filter((f) => (f as { t: string }).t === 'keys')

beforeEach(() => vi.stubGlobal('WebSocket', FakeWebSocket))
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  FakeWebSocket.instances = []
})

function setup(d = detail()) {
  const socket = openSessionSocket('42', { terminal: true, chat: false })
  const ws = FakeWebSocket.instances[0]
  ws.open()
  render(<ControlStrip socket={socket} detail={d} onAnswered={() => {}} />)
  return { socket, ws }
}

describe('ControlStrip', () => {
  it('ControlStrip sends text then Enter as keys', () => {
    const { ws } = setup()
    expect(screen.queryByLabelText('Message')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Claim keyboard' }))
    expect(ws.sent.at(-1)).toEqual({ t: 'claim' })
    ws.push({ t: 'claim', writer: true })

    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'ls -la;' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(keysSent(ws)).toEqual([{ t: 'keys', text: 'ls -la;' }, { t: 'keys', text: '\r' }])
    expect(screen.getByLabelText('Message')).toHaveValue('')

    for (const digit of ['1', '2', '3']) {
      fireEvent.click(screen.getByRole('button', { name: digit }))
      expect(ws.sent.at(-1)).toEqual({ t: 'keys', text: digit })
    }
  })

  it('sends the escape sequence for each key on the bar', () => {
    const { ws } = setup()
    ws.push({ t: 'claim', writer: true })
    const cases: Array<[string, string]> = [
      ['Left', '\x1b[D'], ['Right', '\x1b[C'], ['Up', '\x1b[A'], ['Down', '\x1b[B'],
      ['Esc', '\x1b'], ['Tab', '\t'], ['Enter', '\r'], ['Ctrl-C', '\x03'], ['Ctrl-D', '\x04'],
    ]
    for (const [name, bytes] of cases) {
      fireEvent.click(screen.getByRole('button', { name }))
      expect(ws.sent.at(-1)).toEqual({ t: 'keys', text: bytes })
    }
    // And the bar goes away when another viewer takes the keyboard, because
    // its buttons would otherwise send into a socket that drops them.
    ws.push({ t: 'claim', writer: false, taken: true })
    expect(screen.queryByRole('button', { name: 'Ctrl-C' })).toBeNull()
  })

  it('says why when another viewer took the keyboard', () => {
    const { ws } = setup()
    ws.push({ t: 'claim', writer: true })
    ws.push({ t: 'claim', writer: false, taken: true })
    expect(screen.getByText('another viewer took the keyboard')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Claim keyboard' })).toBeEnabled()
  })

  it('is disabled with Mac offline while the agent is offline', () => {
    const { ws } = setup()
    ws.push({ t: 'claim', writer: true })
    ws.push({ t: 'agent', online: false })
    expect(screen.getByText('Mac offline')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
    expect(screen.getByRole('button', { name: '1' })).toBeDisabled()
  })

  it('shows the answer buttons only for a needs-input dialog with buttons', () => {
    setup(detail(
      { state: 'needs_input', display_state: 'needs_input', needs_input_kind: 'permission',
        markers: [{ id: 7, kind: 'permission', text: 'Run ls?' }] },
      { buttons: [{ choice: 'allow', label: 'Yes' }], reason: null },
    ))
    expect(screen.getByRole('button', { name: 'Yes' })).toBeInTheDocument()
  })

  it('shows the reason for a dialog it cannot answer', () => {
    setup(detail(
      { state: 'needs_input', display_state: 'needs_input', needs_input_kind: 'question',
        markers: [{ id: 7, kind: 'question', multi: true }] },
      { buttons: [], reason: 'Answer in the panel' },
    ))
    expect(screen.getByText('Answer in the panel')).toBeInTheDocument()
  })
})
