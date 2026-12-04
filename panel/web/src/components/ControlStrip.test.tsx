import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import type { SessionDetail } from '@/api/sessions'
import type { Machine } from '@/api/machines'
import type { ComposerApi } from '@/components/composer/ComposerContext'
import { openSessionSocket } from '@/lib/sessionSocket'
import { ControlStrip } from './ControlStrip'

/** A fresh ControlStrip with some of its parts replaced, for the one test that
 *  needs it: every other test runs the real composer parts. */
async function stripWith(mocks: Record<string, () => Promise<unknown>>) {
  vi.resetModules()
  for (const [path, factory] of Object.entries(mocks)) vi.doMock(path, factory)
  try {
    const { ControlStrip: Strip } = await import('./ControlStrip')
    const { openSessionSocket: open } = await import('@/lib/sessionSocket')
    return { Strip, open }
  } finally {
    for (const path of Object.keys(mocks)) vi.doUnmock(path)
  }
}

const MACHINE: Machine = {
  id: 2, name: 'studio', online: false, last_seen_at: null, agent_version: '0.4.0',
  cswap_version: null, cswap_auto: null, roots: null, accounts: null, recent_folders: null,
  has_watchdog: false, non_ended_sessions: 1,
}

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

const keysSent = (ws: FakeWebSocket) =>
  ws.sent.filter((f) => (f as { t: string }).t === 'keys') as Record<string, unknown>[]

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
  it('ControlStrip sends text and Enter as one guarded frame', async () => {
    const { ws } = setup()
    expect(screen.queryByLabelText('Message')).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Claim keyboard' }))
    expect(ws.sent.at(-1)).toEqual({ t: 'claim' })
    ws.push({ t: 'claim', writer: true })

    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'ls -la;' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(keysSent(ws)).toEqual([
      { t: 'keys', text: 'ls -la;', enter: true, guard: 'prompt', ack: expect.any(String) },
    ])
    // Cleared only once the agent acked it.
    expect(screen.getByLabelText('Message')).toHaveValue('ls -la;')
    ws.push({ t: 'ack', ack: keysSent(ws)[0].ack, ok: true })
    await waitFor(() => expect(screen.getByLabelText('Message')).toHaveValue(''))

    for (const digit of ['1', '2', '3']) {
      fireEvent.click(screen.getByRole('button', { name: digit }))
      expect(ws.sent.at(-1)).toEqual({ t: 'keys', text: digit })
    }
  })

  it('names the send chord as this keyboard prints it: Cmd on a Mac, Ctrl elsewhere', () => {
    for (const [platform, hint] of [['MacIntel', 'Cmd+Enter to send'], ['Win32', 'Ctrl+Enter to send'], ['Linux x86_64', 'Ctrl+Enter to send']]) {
      vi.stubGlobal('navigator', { ...navigator, platform, userAgentData: undefined })
      const { ws } = setup()
      ws.push({ t: 'claim', writer: true })
      expect(screen.getByText(hint)).toBeInTheDocument()
      cleanup()
      FakeWebSocket.instances = []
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

  it('keeps the live region to the question, so a note under the buttons is announced once', () => {
    // A live region is there before the question, so the question is
    // announced when it lands.
    setup()
    const before = document.querySelector('[aria-live="polite"]')
    expect(before).not.toBeNull()
    expect(before).toBeEmptyDOMElement()
    cleanup()
    FakeWebSocket.instances = []

    setup(detail(
      { state: 'needs_input', display_state: 'needs_input', needs_input_kind: 'permission',
        markers: [{ id: 7, kind: 'permission', text: 'Run ls?' }] },
      { buttons: [{ choice: 'allow', label: 'Yes' }], reason: null },
    ))
    const live = document.querySelector('[aria-live="polite"]')!
    expect(live).toHaveTextContent('Needs your answer')
    expect(live).toHaveTextContent('Run ls?')
    // The buttons' notes are Notices with their own role: inside a polite
    // region they would be read twice.
    expect(live.contains(screen.getByRole('button', { name: 'Yes' }))).toBe(false)
  })

  it('says to answer in the terminal where core says the panel', () => {
    setup(detail(
      { state: 'needs_input', display_state: 'needs_input', needs_input_kind: 'question',
        markers: [{ id: 7, kind: 'question', multi: true }] },
      { buttons: [], reason: 'Answer in the panel' },
    ))
    expect(screen.getByText('Answer in the terminal')).toBeInTheDocument()
    expect(screen.queryByText('Answer in the panel')).toBeNull()
  })

  it('shows the question form in the answer card for a dialog with questions', () => {
    setup(detail(
      { state: 'needs_input', display_state: 'needs_input', needs_input_kind: 'question',
        markers: [{ id: 7, kind: 'question', text: 'Which colour?' }] },
      {
        buttons: [], reason: null,
        questions: [{ text: 'Which colour?', options: ['Red', 'Blue'], multi: true }],
      },
    ))
    expect(screen.getByRole('checkbox', { name: 'Red' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Review' })).toBeDisabled()
    expect(screen.queryByText('Answer in the terminal')).toBeNull()
  })

  it.each(['permission', 'question', 'elicitation', 'notify', 'startup', 'quota'])(
    'turns the message box off while a %s dialog is open', (kind) => {
      const { ws } = setup(detail(
        { state: 'needs_input', display_state: 'needs_input', needs_input_kind: kind,
          markers: [{ id: 7, kind, text: 'Run ls?' }] },
        { buttons: [], reason: 'Answer in the panel' },
      ))
      ws.push({ t: 'claim', writer: true })
      expect(screen.getByLabelText('Message')).toBeDisabled()
      expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
      expect(screen.getByText('Off while a dialog is open - typing here would answer it'))
        .toBeInTheDocument()
      // The quick keys stay: they are how a startup or usage-limit menu is answered.
      expect(screen.getByRole('button', { name: '1' })).toBeEnabled()
    })

  it('a wm ask question is typed into', () => {
    const { ws } = setup(detail(
      { state: 'needs_input', display_state: 'needs_input', needs_input_kind: 'ask',
        markers: [{ id: 7, kind: 'ask', text: 'Which branch?' }] },
    ))
    ws.push({ t: 'claim', writer: true })
    expect(screen.getByLabelText('Message')).toBeEnabled()
  })

  it('shows the agent refusing a message because a dialog opened', async () => {
    const { ws } = setup()
    ws.push({ t: 'claim', writer: true })
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'yes' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    ws.push({ t: 'ack', ack: keysSent(ws)[0].ack, ok: false, reason: 'dialog_open' })
    expect(await screen.findByText(
      'Not sent - a dialog is open. Answer it with the buttons or in the terminal'))
      .toBeInTheDocument()
    expect(screen.getByLabelText('Message')).toHaveValue('yes')

    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    ws.push({ t: 'ack', ack: keysSent(ws)[1].ack, ok: false, reason: 'offline' })
    expect(await screen.findByText('Not confirmed - check the terminal before sending again'))
      .toBeInTheDocument()
  })

  it('Interrupt sends Esc while the session runs and the box is empty', () => {
    const { ws } = setup()
    ws.push({ t: 'claim', writer: true })
    expect(screen.queryByRole('button', { name: 'Send' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Interrupt' }))
    // Exactly the Esc chip's frame: the same bytes through the same gate.
    expect(ws.sent.at(-1)).toEqual({ t: 'keys', text: '\x1b' })
    fireEvent.click(screen.getByRole('button', { name: 'Esc' }))
    expect(ws.sent.at(-1)).toEqual(ws.sent.at(-2))

    // A session that is not working has nothing to interrupt.
    cleanup()
    FakeWebSocket.instances = []
    const idle = setup(detail({ state: 'idle', display_state: 'idle' }))
    idle.ws.push({ t: 'claim', writer: true })
    expect(screen.queryByRole('button', { name: 'Interrupt' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
  })

  it('typing turns Interrupt back into Send', () => {
    const { ws } = setup()
    ws.push({ t: 'claim', writer: true })
    expect(screen.getByRole('button', { name: 'Interrupt' })).toBeEnabled()
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'and then' } })
    expect(screen.queryByRole('button', { name: 'Interrupt' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    // The message went as the guarded frame; no Esc was typed.
    expect(keysSent(ws)).toEqual([
      { t: 'keys', text: 'and then', enter: true, guard: 'prompt', ack: expect.any(String) },
    ])
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: '' } })
    expect(screen.getByRole('button', { name: 'Interrupt' })).toBeInTheDocument()
  })

  it('the status row says working / waiting for you / Mac offline', () => {
    const { ws } = setup()
    expect(screen.getByText('working')).toBeInTheDocument()
    ws.push({ t: 'agent', online: false })
    expect(screen.getByText('Mac offline')).toBeInTheDocument()
    expect(screen.queryByText('working')).toBeNull()
    expect(screen.getByRole('button', { name: 'Claim keyboard' })).toBeDisabled()
    cleanup()
    FakeWebSocket.instances = []

    setup(detail(
      { state: 'needs_input', display_state: 'needs_input', needs_input_kind: 'permission',
        markers: [{ id: 7, kind: 'permission', tool_name: 'Bash', text: 'Run ls?' }] },
      { buttons: [{ choice: 'allow', label: 'Yes' }], reason: null },
    ))
    expect(screen.getByText('waiting for you')).toBeInTheDocument()
    // The card names what is asking, outside the heading that names the dock.
    expect(screen.getByText('Bash')).toBeInTheDocument()
    expect(screen.getByRole('region', { name: 'Needs your answer' })).toBeInTheDocument()
  })

  describe('drafts and the composer slots', () => {
    let store: Map<string, string>
    // Node's own `localStorage` global shadows jsdom's and is unusable here.
    beforeEach(() => {
      store = new Map()
      vi.stubGlobal('localStorage', {
        getItem: (k: string) => store.get(k) ?? null,
        setItem: (k: string, v: string) => { store.set(k, v) },
        removeItem: (k: string) => { store.delete(k) },
      })
    })

    it('a draft is restored and cleared after a sent message', async () => {
      store.set('wm.draft.42', JSON.stringify({ text: 'where was I', at: Date.now() }))
      const { ws } = setup()
      ws.push({ t: 'claim', writer: true })
      expect(screen.getByLabelText('Message')).toHaveValue('where was I')

      fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'where was I - the tests' } })
      await waitFor(() => expect(JSON.parse(store.get('wm.draft.42')!).text).toBe('where was I - the tests'))

      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
      expect(store.has('wm.draft.42')).toBe(true)
      ws.push({ t: 'ack', ack: keysSent(ws)[0].ack, ok: true })
      await waitFor(() => expect(screen.getByLabelText('Message')).toHaveValue(''))
      expect(store.has('wm.draft.42')).toBe(false)
      // And no late save brings it back.
      await new Promise((resolve) => setTimeout(resolve, 450))
      expect(store.has('wm.draft.42')).toBe(false)
    })

    it('a refused send keeps the draft', async () => {
      const { ws } = setup()
      ws.push({ t: 'claim', writer: true })
      fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'keep me' } })
      // Sent before the 400 ms save: the refusal saves it.
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
      ws.push({ t: 'ack', ack: keysSent(ws)[0].ack, ok: false, reason: 'dialog_open' })
      await screen.findByText('Not sent - a dialog is open. Answer it with the buttons or in the terminal')
      expect(JSON.parse(store.get('wm.draft.42')!).text).toBe('keep me')
      expect(screen.getByLabelText('Message')).toHaveValue('keep me')

      // Unconfirmed is kept too.
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
      ws.push({ t: 'ack', ack: keysSent(ws)[1].ack, ok: false, reason: 'offline' })
      await screen.findByText('Not confirmed - check the terminal before sending again')
      expect(JSON.parse(store.get('wm.draft.42')!).text).toBe('keep me')
    })

    it('a draft typed and left within the 400 ms is kept', () => {
      const { ws } = setup()
      ws.push({ t: 'claim', writer: true })
      fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'leaving now' } })
      cleanup()
      expect(JSON.parse(store.get('wm.draft.42')!).text).toBe('leaving now')
    })
  })

  it('a message ending in @path is sent with a trailing space', async () => {
    const { ws } = setup()
    ws.push({ t: 'claim', writer: true })
    const cases: Array<[string, string]> = [
      ['look at @src/App.tsx', 'look at @src/App.tsx '],
      ['@notes.md', '@notes.md '],
      ['mail me@example.com', 'mail me@example.com'],
      ['@src/a.ts and then', '@src/a.ts and then'],
      ['/review @src/x.ts\nnow', '/review @src/x.ts\nnow'],
    ]
    for (const [typed] of cases) {
      fireEvent.change(screen.getByLabelText('Message'), { target: { value: typed } })
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
      ws.push({ t: 'ack', ack: keysSent(ws).at(-1)!.ack, ok: false, reason: 'offline' })
      await waitFor(() => expect(screen.getByLabelText('Message')).toBeEnabled())
    }
    expect(keysSent(ws).map((f) => f.text)).toEqual(cases.map(([, sent]) => sent))
  })

  it('hands the composer slots its state through ComposerContext', async () => {
    const seen: ComposerApi[] = []
    // A slot that records what the composer hands it.
    const { Strip, open } = await stripWith({
      '@/components/composer/ComposerChips': async () => {
        const { useComposer } = await import('@/components/composer/ComposerContext')
        return { ComposerChips: () => { seen.push(useComposer()); return null } }
      },
    })
    const socket = open('42', { terminal: true, chat: false })
    const ws = FakeWebSocket.instances[0]
    ws.open()
    render(<Strip socket={socket} detail={detail()} onAnswered={() => {}} features />)
    ws.push({ t: 'claim', writer: true })
    const api = seen.at(-1)!
    expect(api).toMatchObject({ writer: true, dialog: false, offline: false, features: true, text: '' })
    expect(api.session.id).toBe(42)
    expect(api.textareaRef.current).toBe(screen.getByLabelText('Message'))

    act(() => api.setText('hello world'))
    expect(screen.getByLabelText('Message')).toHaveValue('hello world')
    const box = screen.getByLabelText('Message') as HTMLTextAreaElement
    box.setSelectionRange(6, 11)
    act(() => seen.at(-1)!.insertAtCaret('there'))
    expect(box).toHaveValue('hello there')
    expect(box.selectionStart).toBe(11)

    act(() => seen.at(-1)!.note('Off while a dialog is open'))
    expect(screen.getByText('Off while a dialog is open')).toBeInTheDocument()

    const sent = vi.fn()
    const off = seen.at(-1)!.onSent(sent)
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    ws.push({ t: 'ack', ack: keysSent(ws)[0].ack, ok: true })
    await waitFor(() => expect(sent).toHaveBeenCalledTimes(1))
    off()
  })

  it('a message that would pass 8192 characters is refused with a note, not sent', async () => {
    const { ws } = setup()
    ws.push({ t: 'claim', writer: true })
    // 8192 typed, ending inside an @ token: the closing space would make 8193.
    const full = `${'a'.repeat(8189)} @x`
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: full } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByText('Too long to send - a message is at most 8192 characters')).toBeInTheDocument()
    expect(keysSent(ws)).toEqual([])
    expect(screen.getByLabelText('Message')).toHaveValue(full)
    // One shorter goes.
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: full.slice(1) } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(keysSent(ws).map((f) => (f.text as string).length)).toEqual([8192])
  })

  it('the Mac offline line carries the offline help sheet for the machine', async () => {
    const { Strip, open } = await stripWith({
      '@/components/OfflineHelp': async () => ({
        OfflineHelp: ({ machine, variant }: { machine: Machine; variant: string }) => <p>help {machine.name} {variant}</p>,
      }),
    })
    const socket = open('42', { terminal: true, chat: false })
    const ws = FakeWebSocket.instances[0]
    ws.open()
    render(<Strip socket={socket} detail={detail()} onAnswered={() => {}} machine={MACHINE} />)
    expect(screen.queryByText('help studio sheet')).toBeNull()
    ws.push({ t: 'agent', online: false })
    expect(screen.getByText('help studio sheet')).toBeInTheDocument()
    ws.push({ t: 'agent', online: true })
    expect(screen.queryByText('help studio sheet')).toBeNull()
  })

  it('the part above the dock is there for a reader without the claim, with the gauge', async () => {
    const { Strip, open } = await stripWith({
      '@/components/composer/ComposerAbove': async () => ({
        ComposerAbove: ({ gauge }: { gauge: boolean }) => <p>above gauge={String(gauge)}</p>,
      }),
    })
    const socket = open('42', { terminal: true, chat: false })
    const ws = FakeWebSocket.instances[0]
    ws.open()
    render(<Strip socket={socket} detail={detail()} onAnswered={() => {}} />)
    expect(screen.getByText('above gauge=true')).toBeInTheDocument()
    // The writer's action row carries the gauge instead (ComposerChips).
    ws.push({ t: 'claim', writer: true })
    expect(screen.getByText('above gauge=false')).toBeInTheDocument()
  })
})
