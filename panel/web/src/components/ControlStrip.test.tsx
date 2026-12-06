import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor } from '@testing-library/react'

import type { SessionDetail } from '@/api/sessions'
import type { Machine } from '@/api/machines'
import type { ComposerApi } from '@/components/composer/ComposerContext'
import { openSessionSocket } from '@/lib/sessionSocket'
import { ControlStrip } from './ControlStrip'
import { LiveFactsContext, NO_FACTS } from '@/chat/derive'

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
  cswap_version: null, roots: null, accounts: null, agents: null, recent_folders: null,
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
      state: 'running', display_state: 'running', needs_input_kind: null, markers: [], agent: 'claude',
      generation: 3, meta: {}, created_at: '2026-11-20T10:00:00Z', last_activity_at: null,
      ended_at: null, end_reason: null, tmux_name: 'cs-42', report: null, report_status: null,
      report_attachments: null, ...over,
    },
    events: [],
    answer,
  }
}

const framesOf = (ws: FakeWebSocket, t: string) =>
  ws.sent.filter((f) => (f as { t: string }).t === t) as Record<string, unknown>[]
const prompts = (ws: FakeWebSocket) => framesOf(ws, 'prompt')

beforeEach(() => vi.stubGlobal('WebSocket', FakeWebSocket))
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  FakeWebSocket.instances = []
})

function setup(d = detail()) {
  const socket = openSessionSocket('42', { chat: false })
  const ws = FakeWebSocket.instances[0]
  ws.open()
  // A chat is on screen, so an offline Mac is said on the status row.
  render(<LiveFactsContext.Provider value={{ ...NO_FACTS, hasChat: true }}><ControlStrip socket={socket} detail={d} onAnswered={() => {}} /></LiveFactsContext.Provider>)
  return { socket, ws }
}

describe('ControlStrip', () => {
  it('Send sends the text as one prompt frame, with no claim', async () => {
    const { ws } = setup()
    // The box is there at once: nothing to claim.
    expect(screen.queryByRole('button', { name: /keyboard/i })).toBeNull()
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'ls -la;\n$(rm -rf ~) "x"' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(prompts(ws)).toEqual([
      { t: 'prompt', text: 'ls -la;\n$(rm -rf ~) "x"', ack: expect.any(String) },
    ])
    expect(framesOf(ws, 'claim')).toEqual([])
    // Cleared only once the agent acked it.
    expect(screen.getByLabelText('Message')).toHaveValue('ls -la;\n$(rm -rf ~) "x"')
    ws.push({ t: 'ack', ack: prompts(ws)[0].ack, ok: true })
    await waitFor(() => expect(screen.getByLabelText('Message')).toHaveValue(''))
  })

  it('has no quick keys and no keyboard claim', () => {
    setup()
    for (const name of ['Left', 'Right', 'Up', 'Down', 'Esc', 'Tab', 'Enter', 'Ctrl-C', 'Ctrl-D', '1']) {
      expect(screen.queryByRole('button', { name })).toBeNull()
    }
    expect(screen.queryByText(/keyboard/i)).toBeNull()
  })

  it('names the send chord as this keyboard prints it: Cmd on a Mac, Ctrl elsewhere', () => {
    for (const [platform, hint] of [['MacIntel', 'Cmd+Enter to send'], ['Win32', 'Ctrl+Enter to send'], ['Linux x86_64', 'Ctrl+Enter to send']]) {
      vi.stubGlobal('navigator', { ...navigator, platform, userAgentData: undefined })
      setup()
      expect(screen.getByText(hint)).toBeInTheDocument()
      cleanup()
      FakeWebSocket.instances = []
    }
  })

  it('Cmd+Enter in the box sends', () => {
    const { ws } = setup()
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'go' } })
    fireEvent.keyDown(screen.getByLabelText('Message'), { key: 'Enter', metaKey: true })
    expect(prompts(ws)).toEqual([{ t: 'prompt', text: 'go', ack: expect.any(String) }])
  })

  it('says Mac offline and drops the box while the agent is offline', () => {
    const { ws } = setup()
    ws.push({ t: 'agent', online: false })
    expect(screen.getByText('Mac offline')).toBeInTheDocument()
    // Nothing to type into while the Mac cannot take it.
    expect(screen.queryByLabelText('Message')).toBeNull()
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull()
  })

  it('shows the answer buttons with the panel\'s words for a needs-input approval', () => {
    setup(detail(
      { state: 'needs_input', display_state: 'needs_input', needs_input_kind: 'permission',
        markers: [{ id: 7, kind: 'permission', request_id: 'req-1', text: 'Run ls?' }] },
      { buttons: [{ decision: 'allow' }], reason: null },
    ))
    expect(screen.getByRole('button', { name: 'Allow' })).toBeInTheDocument()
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
        markers: [{ id: 7, kind: 'permission', request_id: 'req-1', text: 'Run ls?' }] },
      { buttons: [{ decision: 'allow' }], reason: null },
    ))
    const live = document.querySelector('[aria-live="polite"]')!
    expect(live).toHaveTextContent('Needs your answer')
    expect(live).toHaveTextContent('Run ls?')
    // The buttons' notes are Notices with their own role: inside a polite
    // region they would be read twice.
    expect(live.contains(screen.getByRole('button', { name: 'Allow' }))).toBe(false)
  })

  it('shows the question form in the answer card for a dialog with questions', () => {
    setup(detail(
      { state: 'needs_input', display_state: 'needs_input', needs_input_kind: 'question',
        markers: [{ id: 7, kind: 'question', request_id: 'req-1', text: 'Which colour?' }] },
      {
        buttons: [], reason: null,
        questions: [{ text: 'Which colour?', options: ['Red', 'Blue'], multi: true }],
      },
    ))
    expect(screen.getByRole('checkbox', { name: 'Red' })).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Review' })).toBeDisabled()
  })

  it('a startup marker is shown with no buttons, and the box stays', () => {
    setup(detail(
      { state: 'needs_input', display_state: 'needs_input', needs_input_kind: 'startup',
        markers: [{ id: 7, kind: 'startup', request_id: null, text: 'Claude did not start on studio.' }] },
      { buttons: [], reason: 'Answer in the panel' },
    ))
    expect(screen.getByText('Claude did not start on studio.')).toBeInTheDocument()
    expect(screen.queryByText('Answer in the panel')).toBeNull()
    expect(screen.queryByText('Answer in the terminal')).toBeNull()
    expect(screen.getByLabelText('Message')).toBeEnabled()
  })

  it('the box stays on while a dialog is open: the protocol keeps a prompt apart from an answer', () => {
    setup(detail(
      { state: 'needs_input', display_state: 'needs_input', needs_input_kind: 'permission',
        markers: [{ id: 7, kind: 'permission', request_id: 'req-1', text: 'Run ls?' }] },
      { buttons: [{ decision: 'allow' }], reason: null },
    ))
    expect(screen.getByLabelText('Message')).toBeEnabled()
  })

  it.each([
    ['busy', 'Claude is still starting - try again in a moment'],
    ['too_long', 'Too long to send - a message is at most 256 KiB'],
    ['offline', 'Not sent - the Mac is offline'],
    ['not_mapped', 'Not sent - the agent does not know this session'],
    ['stale', 'Not sent - Claude stopped before it got it'],
    ['model_command', "Use the model chip - it changes this session's model, not the Mac's default"],
    ['not_confirmed', 'Not confirmed - check the chat before sending again'],
    ['not_connected', 'Not confirmed - check the chat before sending again'],
  ])('a %s ack keeps the text and says why', async (reason, text) => {
    const { ws } = setup()
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'yes' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    ws.push({ t: 'ack', ack: prompts(ws)[0].ack, ok: false, reason })
    expect(await screen.findByText(text)).toBeInTheDocument()
    expect(screen.getByLabelText('Message')).toHaveValue('yes')
  })

  it('Send while a turn runs sends the prompt and says it is queued until the turn ends', async () => {
    const { ws } = setup()
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'and then the tests' } })
    // Typing turns Stop into Send, even while it works.
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(prompts(ws)).toEqual([{ t: 'prompt', text: 'and then the tests', ack: expect.any(String) }])
    ws.push({ t: 'ack', ack: prompts(ws)[0].ack, ok: true, queued: true })
    expect(await screen.findByText('Queued - Claude reads it when this turn ends')).toBeInTheDocument()
    expect(screen.getByLabelText('Message')).toHaveValue('')
  })

  it('Send during a Codex turn says the text went into the running turn', async () => {
    const { ws } = setup()
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'also check the docs' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    ws.push({ t: 'ack', ack: prompts(ws)[0].ack, ok: true, steered: true })
    expect(await screen.findByText('Sent into the running turn')).toBeInTheDocument()
    expect(screen.queryByText(/Queued/)).toBeNull()
    expect(screen.getByLabelText('Message')).toHaveValue('')
  })

  it('a steer that came too late started a turn of its own and says nothing', async () => {
    const { ws } = setup()
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'late' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    ws.push({ t: 'ack', ack: prompts(ws)[0].ack, ok: true, steered: false })
    await waitFor(() => expect(screen.getByLabelText('Message')).toHaveValue(''))
    expect(screen.queryByText('Sent into the running turn')).toBeNull()
  })

  it('the queued line goes once the turn has ended', async () => {
    const socket = openSessionSocket('42', { chat: false })
    const ws = FakeWebSocket.instances[0]
    ws.open()
    const view = render(<ControlStrip socket={socket} detail={detail()} onAnswered={() => {}} />)
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'next' } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    ws.push({ t: 'ack', ack: prompts(ws)[0].ack, ok: true, queued: true })
    await screen.findByText('Queued - Claude reads it when this turn ends')
    view.rerender(<ControlStrip socket={socket} detail={detail({ state: 'idle', display_state: 'idle' })} onAnswered={() => {}} />)
    await waitFor(() => expect(screen.queryByText('Queued - Claude reads it when this turn ends')).toBeNull())
  })

  it('Stop interrupts while the session runs and the box is empty, with no claim', () => {
    const { ws } = setup()
    expect(screen.queryByRole('button', { name: 'Send' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }))
    expect(framesOf(ws, 'interrupt')).toEqual([{ t: 'interrupt', ack: expect.any(String) }])
    expect(framesOf(ws, 'keys')).toEqual([])

    // A session that is not working has nothing to stop.
    cleanup()
    FakeWebSocket.instances = []
    setup(detail({ state: 'idle', display_state: 'idle' }))
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull()
    expect(screen.getByRole('button', { name: 'Send' })).toBeDisabled()
  })

  it('a Stop the agent did not take says so', async () => {
    const { ws } = setup()
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }))
    ws.push({ t: 'ack', ack: framesOf(ws, 'interrupt')[0].ack, ok: false, reason: 'not_confirmed' })
    expect(await screen.findByText('Not stopped - try again')).toBeInTheDocument()
  })

  it('a Stop pressed again before its ack sends one interrupt, and works again after', async () => {
    const { ws } = setup()
    const stop = screen.getByRole('button', { name: 'Stop' })
    fireEvent.click(stop)
    fireEvent.click(stop)
    fireEvent.click(stop)
    expect(framesOf(ws, 'interrupt')).toHaveLength(1)
    expect(stop).toBeDisabled()
    ws.push({ t: 'ack', ack: framesOf(ws, 'interrupt')[0].ack, ok: true })
    await waitFor(() => expect(screen.getByRole('button', { name: 'Stop' })).toBeEnabled())
    fireEvent.click(screen.getByRole('button', { name: 'Stop' }))
    expect(framesOf(ws, 'interrupt')).toHaveLength(2)
  })

  it('typing turns Stop back into Send', () => {
    const { ws } = setup()
    expect(screen.getByRole('button', { name: 'Stop' })).toBeEnabled()
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'and then' } })
    expect(screen.queryByRole('button', { name: 'Stop' })).toBeNull()
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    // The message went as a prompt; nothing was interrupted.
    expect(prompts(ws)).toEqual([{ t: 'prompt', text: 'and then', ack: expect.any(String) }])
    expect(framesOf(ws, 'interrupt')).toEqual([])
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: '' } })
    expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument()
  })

  it('the status row says working / waiting for you / Mac offline', () => {
    const { ws } = setup()
    expect(screen.getByText('working')).toBeInTheDocument()
    ws.push({ t: 'agent', online: false })
    expect(screen.getByText('Mac offline')).toBeInTheDocument()
    expect(screen.queryByText('working')).toBeNull()
    cleanup()
    FakeWebSocket.instances = []

    setup(detail(
      { state: 'needs_input', display_state: 'needs_input', needs_input_kind: 'permission',
        markers: [{ id: 7, kind: 'permission', request_id: 'req-1', tool_name: 'Bash', text: 'Run ls?' }] },
      { buttons: [{ decision: 'allow' }], reason: null },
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
      expect(screen.getByLabelText('Message')).toHaveValue('where was I')

      fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'where was I - the tests' } })
      await waitFor(() => expect(JSON.parse(store.get('wm.draft.42')!).text).toBe('where was I - the tests'))

      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
      expect(store.has('wm.draft.42')).toBe(true)
      ws.push({ t: 'ack', ack: prompts(ws)[0].ack, ok: true })
      await waitFor(() => expect(screen.getByLabelText('Message')).toHaveValue(''))
      expect(store.has('wm.draft.42')).toBe(false)
      // And no late save brings it back.
      await new Promise((resolve) => setTimeout(resolve, 450))
      expect(store.has('wm.draft.42')).toBe(false)
    })

    it('a refused send keeps the draft', async () => {
      const { ws } = setup()
      fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'keep me' } })
      // Sent before the 400 ms save: the refusal saves it.
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
      ws.push({ t: 'ack', ack: prompts(ws)[0].ack, ok: false, reason: 'busy' })
      await screen.findByText('Claude is still starting - try again in a moment')
      expect(JSON.parse(store.get('wm.draft.42')!).text).toBe('keep me')
      expect(screen.getByLabelText('Message')).toHaveValue('keep me')

      // Unconfirmed is kept too.
      fireEvent.click(screen.getByRole('button', { name: 'Send' }))
      ws.push({ t: 'ack', ack: prompts(ws)[1].ack, ok: false, reason: 'not_confirmed' })
      await screen.findByText('Not confirmed - check the chat before sending again')
      expect(JSON.parse(store.get('wm.draft.42')!).text).toBe('keep me')
    })

    it('a draft typed and left within the 400 ms is kept', () => {
      setup()
      fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'leaving now' } })
      cleanup()
      expect(JSON.parse(store.get('wm.draft.42')!).text).toBe('leaving now')
    })
  })

  it('a message ending in @path is sent with a trailing space', async () => {
    const { ws } = setup()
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
      ws.push({ t: 'ack', ack: prompts(ws).at(-1)!.ack, ok: false, reason: 'offline' })
      await waitFor(() => expect(screen.getByLabelText('Message')).toBeEnabled())
    }
    expect(prompts(ws).map((f) => f.text)).toEqual(cases.map(([, sent]) => sent))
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
    const socket = open('42', { chat: false })
    const ws = FakeWebSocket.instances[0]
    ws.open()
    render(<Strip socket={socket} detail={detail()} onAnswered={() => {}} features />)
    const api = seen.at(-1)!
    expect(api).toMatchObject({ offline: false, features: true, text: '' })
    expect(api).not.toHaveProperty('writer')
    expect(api).not.toHaveProperty('dialog')
    expect(api.session.id).toBe(42)
    expect(api.textareaRef.current).toBe(screen.getByLabelText('Message'))

    act(() => api.setText('hello world'))
    expect(screen.getByLabelText('Message')).toHaveValue('hello world')
    const box = screen.getByLabelText('Message') as HTMLTextAreaElement
    box.setSelectionRange(6, 11)
    act(() => seen.at(-1)!.insertAtCaret('there'))
    expect(box).toHaveValue('hello there')
    expect(box.selectionStart).toBe(11)

    act(() => seen.at(-1)!.note('A note from a slot'))
    expect(screen.getByText('A note from a slot')).toBeInTheDocument()

    const sent = vi.fn()
    const off = seen.at(-1)!.onSent(sent)
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    ws.push({ t: 'ack', ack: prompts(ws)[0].ack, ok: true })
    await waitFor(() => expect(sent).toHaveBeenCalledTimes(1))
    off()
  })

  it('a message over 256 KiB is refused with a note, not sent', async () => {
    const { ws } = setup()
    const full = 'a'.repeat(256 * 1024 + 1)
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: full } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(await screen.findByText('Too long to send - a message is at most 256 KiB')).toBeInTheDocument()
    expect(prompts(ws)).toEqual([])
    expect(screen.getByLabelText('Message')).toHaveValue(full)
    // The limit is bytes: 128 Ki two-byte characters is exactly it, and goes.
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'é'.repeat(128 * 1024) } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(prompts(ws)).toHaveLength(1)
    // One byte more does not.
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: `${'é'.repeat(128 * 1024)}a` } })
    fireEvent.click(screen.getByRole('button', { name: 'Send' }))
    expect(prompts(ws)).toHaveLength(1)
  })

  it('the Mac offline line carries the offline help sheet for the machine', async () => {
    const { Strip, open } = await stripWith({
      '@/components/OfflineHelp': async () => ({
        OfflineHelp: ({ machine, variant }: { machine: Machine; variant: string }) => <p>help {machine.name} {variant}</p>,
      }),
    })
    const socket = open('42', { chat: false })
    const ws = FakeWebSocket.instances[0]
    ws.open()
    // The module the reloaded strip reads its facts from.
    const facts = await import('@/chat/derive')
    render(<facts.LiveFactsContext.Provider value={{ ...facts.NO_FACTS, hasChat: true }}><Strip socket={socket} detail={detail()} onAnswered={() => {}} machine={MACHINE} /></facts.LiveFactsContext.Provider>)
    expect(screen.queryByText('help studio sheet')).toBeNull()
    ws.push({ t: 'agent', online: false })
    expect(screen.getByText('help studio sheet')).toBeInTheDocument()
    ws.push({ t: 'agent', online: true })
    expect(screen.queryByText('help studio sheet')).toBeNull()
  })

  it('the part above the dock carries no gauge: the action row has it', async () => {
    const { Strip, open } = await stripWith({
      '@/components/composer/ComposerAbove': async () => ({
        ComposerAbove: ({ gauge }: { gauge: boolean }) => <p>above gauge={String(gauge)}</p>,
      }),
    })
    const socket = open('42', { chat: false })
    FakeWebSocket.instances[0].open()
    render(<Strip socket={socket} detail={detail()} onAnswered={() => {}} />)
    expect(screen.getByText('above gauge=false')).toBeInTheDocument()
  })
})
