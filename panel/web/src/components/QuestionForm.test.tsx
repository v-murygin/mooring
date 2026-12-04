import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import type { AnswerQuestion, SessionDetail } from '@/api/sessions'
import { openSessionSocket } from '@/lib/sessionSocket'
import { AnswerButtons } from './AnswerButtons'
import { QuestionForm } from './QuestionForm'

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
    if (frame.t === 'claim') setTimeout(() => this.push({ t: 'claim', writer: true }), 0)
  }
  close() { this.readyState = 3; this.onclose?.() }
  open() { this.readyState = 1; this.onopen?.() }
  push(frame: unknown) { act(() => this.onmessage?.({ data: JSON.stringify(frame) })) }
}

const COLOUR: AnswerQuestion = { text: 'Which colour?', options: ['Red', 'Blue'], multi: false }
const TOPPINGS: AnswerQuestion = { text: 'Which toppings?', options: ['Cheese', 'Ham', 'Olives'], multi: true }

function detail(questions: AnswerQuestion[], markerId = 7): SessionDetail {
  return {
    session: {
      id: 42, machine_id: 2, machine_name: 'studio', online: true, account: 1, origin: 'platform',
      title: 'Fix it', cwd: '/Users/me/app', model: 'opus', effort: 'high', permission_mode: 'auto',
      state: 'needs_input', display_state: 'needs_input', needs_input_kind: 'question',
      markers: [{ id: markerId, kind: 'question', text: questions[0].text }], generation: 3, meta: {},
      created_at: '2026-11-20T10:00:00Z', last_activity_at: null, ended_at: null, end_reason: null,
      tmux_name: 'cs-42', report: null, report_status: null, report_attachments: null,
    },
    events: [],
    answer: { buttons: [], reason: null, questions },
  }
}

type Reply = { status: number; body: unknown }
let answerReply: Reply
let reopenReply: unknown
const fetchMock = vi.fn()

const bodyOf = (call: unknown[]) => JSON.parse((call[1] as RequestInit).body as string)
const calls = (part: string) => fetchMock.mock.calls.filter(([url]) => String(url).includes(part))
const keysSent = (ws: FakeWebSocket) => ws.sent.filter((f) => f.t === 'keys')

beforeEach(() => {
  answerReply = { status: 200, body: { keys: '\x1b[B\r\r', expect: 'Blue' } }
  reopenReply = { reopened: true }
  fetchMock.mockReset().mockImplementation(async (url: string) => {
    if (url.endsWith('/reopen')) return new Response(JSON.stringify(reopenReply))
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

function setup(questions: AnswerQuestion[]) {
  const onAnswered = vi.fn()
  const socket = openSessionSocket('42', { terminal: true, chat: false })
  const ws = FakeWebSocket.instances[0]
  ws.open()
  ws.push({ t: 'claim', writer: true })
  const view = render(<QuestionForm socket={socket} detail={detail(questions)} onAnswered={onAnswered} />)
  return { ws, onAnswered, socket, view }
}

const next = () => screen.getByRole('button', { name: /^(Next|Review)$/ })
const click = (name: string | RegExp) => fireEvent.click(screen.getByRole('button', { name }))

describe('QuestionForm', () => {
  it('shows one question at a time with its position', () => {
    setup([COLOUR, TOPPINGS])
    expect(screen.getByText('Question 1 of 2')).toBeInTheDocument()
    expect(screen.getByText('Which colour?')).toBeInTheDocument()
    expect(screen.queryByText('Which toppings?')).toBeNull()
    expect(screen.getAllByRole('radio')).toHaveLength(3)
    expect(screen.getByRole('radio', { name: 'Red' })).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'Other' })).toBeInTheDocument()
    expect(screen.getByLabelText('Other answer')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Back' })).toBeDisabled()
    expect(next()).toHaveAccessibleName('Next')
  })

  it('has no position header for one question, and Next reads Review on the last', () => {
    setup([TOPPINGS])
    expect(screen.queryByText(/Question \d of/)).toBeNull()
    expect(next()).toHaveAccessibleName('Review')
  })

  it('Next stays disabled until a single-select question is answered', () => {
    setup([COLOUR, TOPPINGS])
    expect(next()).toBeDisabled()
    fireEvent.click(screen.getByRole('radio', { name: 'Blue' }))
    expect(next()).toBeEnabled()
    fireEvent.click(next())
    expect(screen.getByText('Question 2 of 2')).toBeInTheDocument()
    expect(screen.getByText('Which toppings?')).toBeInTheDocument()
    expect(screen.getAllByRole('checkbox')).toHaveLength(4)
  })

  it('choosing Other on a single-select focuses the input and needs non-blank text', () => {
    setup([COLOUR])
    fireEvent.click(screen.getByRole('radio', { name: 'Red' }))
    fireEvent.click(screen.getByRole('radio', { name: 'Other' }))
    expect(screen.getByLabelText('Other answer')).toHaveFocus()
    expect(screen.getByRole('radio', { name: 'Red' })).not.toBeChecked()
    expect(next()).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Other answer'), { target: { value: '   ' } })
    expect(next()).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Other answer'), { target: { value: 'Green' } })
    expect(next()).toBeEnabled()
    // Picking an option again leaves Other.
    fireEvent.click(screen.getByRole('radio', { name: 'Blue' }))
    expect(screen.getByRole('radio', { name: 'Other' })).not.toBeChecked()
  })

  it('a multi-select toggles, and needs a tick or Other text', () => {
    setup([TOPPINGS])
    expect(next()).toBeDisabled()
    const ham = screen.getByRole('checkbox', { name: 'Ham' })
    fireEvent.click(ham)
    expect(ham).toBeChecked()
    expect(next()).toBeEnabled()
    fireEvent.click(ham)
    expect(ham).not.toBeChecked()
    expect(next()).toBeDisabled()
    fireEvent.change(screen.getByLabelText('Other answer'), { target: { value: 'Pineapple' } })
    expect(screen.getByRole('checkbox', { name: 'Other' })).toBeChecked()
    expect(next()).toBeEnabled()
    fireEvent.click(screen.getByRole('checkbox', { name: 'Other' }))
    expect(next()).toBeDisabled()
  })

  it('the Other text is one line without control characters', () => {
    setup([COLOUR])
    fireEvent.change(screen.getByLabelText('Other answer'), { target: { value: 'a\tb\u0007c' } })
    expect(screen.getByLabelText('Other answer')).toHaveValue('abc')
    expect(screen.getByLabelText('Other answer')).toHaveAttribute('maxlength', '1000')
  })

  it('Back returns with the picks kept', () => {
    setup([COLOUR, TOPPINGS])
    fireEvent.click(screen.getByRole('radio', { name: 'Blue' }))
    fireEvent.click(next())
    click('Back')
    expect(screen.getByText('Question 1 of 2')).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'Blue' })).toBeChecked()
  })

  it('the review lists each question with its answer', () => {
    setup([COLOUR, TOPPINGS])
    fireEvent.click(screen.getByRole('radio', { name: 'Blue' }))
    fireEvent.click(next())
    fireEvent.click(screen.getByRole('checkbox', { name: 'Olives' }))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Cheese' }))
    fireEvent.change(screen.getByLabelText('Other answer'), { target: { value: ' Pineapple ' } })
    fireEvent.click(next())
    expect(screen.getByText('Review your answers')).toBeInTheDocument()
    expect(screen.getByText('Which colour?')).toBeInTheDocument()
    expect(screen.getByText('Blue')).toBeInTheDocument()
    expect(screen.getByText('Which toppings?')).toBeInTheDocument()
    expect(screen.getByText('Cheese, Olives, "Pineapple"')).toBeInTheDocument()
    click('Back')
    expect(screen.getByText('Question 2 of 2')).toBeInTheDocument()
    expect(screen.getByRole('checkbox', { name: 'Cheese' })).toBeChecked()
  })

  it('a single multi-select question still gets the review, and a single Other shows in quotes', () => {
    setup([COLOUR])
    fireEvent.change(screen.getByLabelText('Other answer'), { target: { value: 'Green' } })
    fireEvent.click(next())
    expect(screen.getByText('"Green"')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Submit' })).toBeInTheDocument()
  })

  it('Submit posts one answer per question and types core\'s keys', async () => {
    const { ws, onAnswered } = setup([COLOUR, TOPPINGS])
    fireEvent.click(screen.getByRole('radio', { name: 'Blue' }))
    fireEvent.click(next())
    fireEvent.click(screen.getByRole('checkbox', { name: 'Olives' }))
    fireEvent.click(screen.getByRole('checkbox', { name: 'Cheese' }))
    fireEvent.change(screen.getByLabelText('Other answer'), { target: { value: ' Pineapple ' } })
    fireEvent.click(next())
    click('Submit')
    await waitFor(() => expect(keysSent(ws)).toHaveLength(1))
    expect(calls('/answers')).toHaveLength(1)
    expect(calls('/answers')[0][0]).toBe('/_api/sessions/42/answers')
    expect(bodyOf(calls('/answers')[0])).toEqual({
      marker_id: 7, generation: 3,
      answers: [{ picks: [1] }, { picks: [0, 2], other: 'Pineapple' }],
    })
    const frame = keysSent(ws)[0] as { ack: string }
    // Core's keys and expect go as they are; the text is not sent separately.
    expect(keysSent(ws)).toEqual([
      { t: 'keys', text: '\x1b[B\r\r', expect: 'Blue', ack: expect.any(String) },
    ])
    ws.push({ t: 'ack', ack: frame.ack, ok: true })
    expect(await screen.findByText('Answered - sent')).toBeInTheDocument()
    expect(keysSent(ws)).toHaveLength(1)
    expect(calls('/reopen')).toHaveLength(0)
    expect(onAnswered).toHaveBeenCalled()
    expect(screen.queryByRole('button', { name: 'Submit' })).toBeNull()
  })

  it('a single-select Other posts the text with no picks', async () => {
    const { ws } = setup([COLOUR])
    fireEvent.change(screen.getByLabelText('Other answer'), { target: { value: 'Green' } })
    fireEvent.click(next())
    click('Submit')
    await waitFor(() => expect(keysSent(ws)).toHaveLength(1))
    expect(bodyOf(calls('/answers')[0]).answers).toEqual([{ picks: [], other: 'Green' }])
  })

  it('the controls are disabled while sending', async () => {
    const { ws } = setup([TOPPINGS])
    fireEvent.click(screen.getByRole('checkbox', { name: 'Ham' }))
    fireEvent.click(next())
    click('Submit')
    await waitFor(() => expect(keysSent(ws)).toHaveLength(1))
    expect(screen.getByRole('button', { name: 'Submit' })).toBeDisabled()
    expect(screen.getByRole('button', { name: 'Back' })).toBeDisabled()
    expect(calls('/answers')).toHaveLength(1)
  })

  it('an unconfirmed send reopens the question and says so', async () => {
    const { ws } = setup([TOPPINGS])
    fireEvent.click(screen.getByRole('checkbox', { name: 'Ham' }))
    fireEvent.click(next())
    click('Submit')
    await waitFor(() => expect(keysSent(ws)).toHaveLength(1))
    const frame = keysSent(ws)[0] as { ack: string }
    ws.push({ t: 'ack', ack: frame.ack, ok: false, reason: 'offline' })
    expect(await screen.findByText('Not sent - press again')).toBeInTheDocument()
    expect(calls('/reopen')).toHaveLength(1)
    expect(calls('/reopen')[0][0]).toBe('/_api/sessions/42/answers/7/reopen')
    expect(bodyOf(calls('/reopen')[0])).toEqual({ generation: 3 })
    // The form is still there to submit again.
    expect(screen.getByRole('button', { name: 'Submit' })).toBeEnabled()
  })

  it('a stale question shows core\'s 409 message and sends nothing', async () => {
    answerReply = { status: 409, body: { detail: 'This question is no longer open' } }
    const { ws, onAnswered } = setup([TOPPINGS])
    fireEvent.click(screen.getByRole('checkbox', { name: 'Ham' }))
    fireEvent.click(next())
    click('Submit')
    expect(await screen.findByText('This question is no longer open')).toBeInTheDocument()
    expect(keysSent(ws)).toHaveLength(0)
    expect(onAnswered).toHaveBeenCalled()
  })

  it('a new marker starts from the first question again', () => {
    const { socket, view } = setup([COLOUR, TOPPINGS])
    fireEvent.click(screen.getByRole('radio', { name: 'Blue' }))
    fireEvent.click(next())
    expect(screen.getByText('Question 2 of 2')).toBeInTheDocument()
    view.rerender(<QuestionForm socket={socket} detail={detail([COLOUR, TOPPINGS], 8)} onAnswered={() => {}} />)
    expect(screen.getByText('Question 1 of 2')).toBeInTheDocument()
    expect(screen.getByRole('radio', { name: 'Blue' })).not.toBeChecked()
  })

  it('renders nothing for a dialog without questions, and AnswerButtons nothing for a form', () => {
    const socket = openSessionSocket('42', { terminal: true, chat: false })
    const plain = detail([COLOUR])
    delete plain.answer.questions
    const { container } = render(<QuestionForm socket={socket} detail={plain} onAnswered={() => {}} />)
    expect(container).toBeEmptyDOMElement()
    cleanup()
    const form = render(<AnswerButtons socket={socket} detail={detail([COLOUR])} onAnswered={() => {}} />)
    expect(form.container).toBeEmptyDOMElement()
  })
})
