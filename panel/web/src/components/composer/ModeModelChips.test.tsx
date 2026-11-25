import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

import type { SessionDetail } from '@/api/sessions'
import { useEffect } from 'react'

import { LiveFactsContext, LiveFactsProvider, NO_FACTS, usePublishLiveFacts, type LiveFacts } from '@/chat/derive'
import { ControlStrip } from '@/components/ControlStrip'
import { holdMode } from '@/lib/heldMode'
import { clearRestart, useModelRestart } from '@/lib/modelRestart'
import { openSessionSocket } from '@/lib/sessionSocket'

// The restart's requests; everything else in the module stays real.
const api = vi.hoisted(() => ({
  stopSession: vi.fn(),
  resumeSession: vi.fn(),
  getSession: vi.fn(),
  waitForCommand: vi.fn(),
}))
vi.mock('@/api/sessions', async (original) => ({ ...(await original<object>()), ...api }))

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
  send(data: string) { this.sent.push(JSON.parse(data)) }
  close() { this.readyState = 3; this.onclose?.() }
  open() { this.readyState = 1; this.onopen?.() }
  push(frame: unknown) { act(() => this.onmessage?.({ data: JSON.stringify(frame) })) }
}

function detail(over: Partial<SessionDetail['session']> = {}): SessionDetail {
  return {
    session: {
      id: 42, machine_id: 2, machine_name: 'studio', online: true, account: 1, origin: 'platform',
      title: 'Fix it', cwd: '/Users/me/app', model: 'opus', effort: 'high', permission_mode: 'auto',
      state: 'idle', display_state: 'idle', needs_input_kind: null, markers: [],
      generation: 3, meta: {}, created_at: '2026-11-20T10:00:00Z', last_activity_at: null,
      ended_at: null, end_reason: null, tmux_name: 'cs-42', report: null, report_status: null,
      report_attachments: null, ...over,
    },
    events: [],
    answer: { buttons: [], reason: null },
  }
}

beforeEach(() => vi.stubGlobal('WebSocket', FakeWebSocket))
afterEach(() => {
  cleanup()
  vi.unstubAllGlobals()
  vi.clearAllMocks()
  FakeWebSocket.instances = []
  clearRestart(42)
  holdMode(42, null)
})

/** What the Session frame reads from the restart store (it says it under its header). */
function RestartProbe() {
  const { busy, outcome } = useModelRestart(42)
  return <p data-testid="restart">{busy ?? outcome ?? ''}</p>
}

/** The real composer on the real socket, as the writer, with these live facts. */
function setup({ d = detail(), facts = NO_FACTS, features = true }: {
  d?: SessionDetail; facts?: Partial<LiveFacts>; features?: boolean
} = {}) {
  const socket = openSessionSocket('42', { terminal: true, chat: false })
  const ws = FakeWebSocket.instances[0]
  ws.open()
  const tree = (f: Partial<LiveFacts>, dd: SessionDetail) => (
    <LiveFactsContext.Provider value={{ ...NO_FACTS, ...f }}>
      <ControlStrip socket={socket} detail={dd} onAnswered={() => {}} features={features} />
    </LiveFactsContext.Provider>
  )
  const view = render(tree(facts, d))
  ws.push({ t: 'claim', writer: true })
  return { ws, rerender: (f: Partial<LiveFacts>, dd = d) => view.rerender(tree(f, dd)) }
}

const modeChip = () => screen.getByRole('button', { name: /^Permission mode:/ })
const modelChip = () => screen.getByRole('button', { name: /^Model:/ })
const modeFrames = (ws: FakeWebSocket) => ws.sent.filter((f) => f.t === 'mode')

function openMenu(chip: HTMLElement) {
  fireEvent.keyDown(chip, { key: 'Enter' })
  return screen.getByRole('menu')
}

function pickMode(word: string) {
  fireEvent.click(within(openMenu(modeChip())).getByRole('menuitemradio', { name: word }))
}

describe('ModeModelChips - mode', () => {
  it("shows the live mode over the row's launch mode", () => {
    const { rerender } = setup()
    expect(modeChip()).toHaveAccessibleName('Permission mode: Auto')
    rerender({ permissionMode: 'plan' })
    expect(modeChip()).toHaveAccessibleName('Permission mode: Plan')
  })

  it('lists the Shift+Tab cycle, with Bypass only for a bypass start', () => {
    setup({ d: detail({ permission_mode: 'manual' }) })
    const items = within(openMenu(modeChip())).getAllByRole('menuitemradio')
    expect(items.map((i) => i.textContent)).toEqual(['Ask first', 'Accept edits', 'Plan', 'Auto'])
    expect(items[0]).toHaveAttribute('aria-checked', 'true')
    cleanup()
    FakeWebSocket.instances = []
    setup({ d: detail({ permission_mode: 'bypassPermissions' }) })
    expect(within(openMenu(modeChip())).getAllByRole('menuitemradio').map((i) => i.textContent))
      .toEqual(['Ask first', 'Accept edits', 'Plan', 'Bypass', 'Auto'])
  })

  it('picking Plan sends setMode(plan) and shows the acked mode until the transcript moves', async () => {
    const { ws, rerender } = setup({ facts: { permissionMode: 'manual' } })
    pickMode('Plan')
    expect(modeFrames(ws)).toEqual([{ t: 'mode', target: 'plan', ack: expect.any(String) }])
    expect(ws.sent.some((f) => f.t === 'keys')).toBe(false)
    await waitFor(() => expect(modeChip()).toHaveAttribute('aria-busy', 'true'))
    ws.push({ t: 'ack', ack: modeFrames(ws)[0].ack, ok: true, mode: 'plan' })
    await waitFor(() => expect(modeChip()).toHaveAccessibleName('Permission mode: Plan'))
    // Shift+Tab writes no transcript line: the transcript still says manual.
    rerender({ permissionMode: 'manual', contextTokens: 10 })
    expect(modeChip()).toHaveAccessibleName('Permission mode: Plan')
    // A newer mode in the transcript takes over.
    rerender({ permissionMode: 'acceptEdits' })
    expect(modeChip()).toHaveAccessibleName('Permission mode: Accept edits')
  })

  it.each([
    ['mode_unreachable', "Plan is not in this session's mode cycle - it was started without it"],
    ['dialog_open', 'Off while a dialog is open'],
    ['mode_unknown', 'Could not read the mode on screen - check the terminal'],
    ['busy', 'A mode switch is already running'],
    ['offline', 'Not confirmed - check the terminal'],
    ['tmux_refused', 'Not confirmed - check the terminal'],
    ['forbidden', 'Not confirmed - check the terminal'],
  ])('a %s refusal says so in the note line and shows the mode on screen', async (reason, text) => {
    const { ws } = setup()
    pickMode('Plan')
    ws.push({ t: 'ack', ack: modeFrames(ws)[0].ack, ok: false, mode: 'acceptEdits', reason })
    expect(await screen.findByText(text)).toBeInTheDocument()
    expect(modeChip()).toHaveAccessibleName('Permission mode: Accept edits')
  })

  it('an unanswered switch is not confirmed and keeps the chip as it was', async () => {
    vi.useFakeTimers()
    try {
      setup()
      pickMode('Plan')
      await act(async () => { vi.advanceTimersByTime(10_001) })
      expect(screen.getByText('Not confirmed - check the terminal')).toBeInTheDocument()
      expect(modeChip()).toHaveAccessibleName('Permission mode: Auto')
    } finally {
      vi.useRealTimers()
    }
  })
})

describe('ModeModelChips - model', () => {
  beforeEach(() => {
    api.stopSession.mockResolvedValue({ command_id: 'c-stop' })
    api.resumeSession.mockResolvedValue({ command_id: 'c-resume' })
    api.waitForCommand.mockResolvedValue({ id: 'c-stop', type: 'stop', status: 'done', detail: null })
    api.getSession.mockResolvedValue(detail({ state: 'ended' }))
  })

  it('shows the live model as its alias over the row', () => {
    const { rerender } = setup()
    expect(modelChip()).toHaveAccessibleName('Model: opus, effort high')
    rerender({ model: 'claude-opus-5-5' })
    expect(modelChip()).toHaveAccessibleName('Model: opus, effort high')
    cleanup()
    FakeWebSocket.instances = []
    // A row with no model of its own (a local `wm run` row) takes the live one.
    setup({ d: detail({ model: null }), facts: { model: 'claude-sonnet-5-5' } })
    expect(modelChip()).toHaveAccessibleName('Model: sonnet, effort high')
  })

  it('a pick restarts with the new model after a confirmation, and never types /model', async () => {
    const { ws } = setup({ facts: { permissionMode: 'plan' } })
    // A draft in the box stays a draft: the confirmation's submit is not the composer's.
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'half typed' } })
    fireEvent.click(within(openMenu(modelChip())).getByRole('menuitemradio', { name: 'sonnet' }))
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent('Restart cs-42 on sonnet?')
    expect(api.stopSession).not.toHaveBeenCalled()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Restart' }))
    await waitFor(() => expect(api.resumeSession).toHaveBeenCalledWith(42, {
      model: 'sonnet', effort: 'high', permission_mode: 'plan',
    }))
    expect(api.stopSession).toHaveBeenCalledWith(42)
    expect(api.waitForCommand).toHaveBeenCalledWith('c-stop')
    // Resumed only once the row had ended.
    expect(api.getSession.mock.invocationCallOrder[0]).toBeLessThan(api.resumeSession.mock.invocationCallOrder[0])
    expect(ws.sent.filter((f) => f.t === 'keys')).toEqual([])
    expect(screen.getByLabelText('Message')).toHaveValue('half typed')
  })

  it('a model or effort outside the lists shows checked, and picking a base alias from it asks', async () => {
    setup({ d: detail({ model: 'sonnet[1m]', effort: 'ultra' }) })
    const menu = openMenu(modelChip())
    const models = within(menu).getAllByRole('menuitemradio')
    expect(models.map((i) => i.textContent)).toContain('sonnet[1m]')
    expect(within(menu).getByRole('menuitemradio', { name: 'sonnet[1m]' })).toHaveAttribute('aria-checked', 'true')
    expect(within(menu).getByRole('menuitemradio', { name: 'ultra' })).toHaveAttribute('aria-checked', 'true')
    expect(within(menu).getByRole('menuitemradio', { name: 'sonnet' })).toHaveAttribute('aria-checked', 'false')
    fireEvent.click(within(menu).getByRole('menuitemradio', { name: 'sonnet' }))
    expect(await screen.findByRole('dialog')).toHaveTextContent('Restart cs-42 on sonnet?')
    expect(api.stopSession).not.toHaveBeenCalled()
  })

  it('an effort pick restarts with the new effort and the current model', async () => {
    setup()
    fireEvent.click(within(openMenu(modelChip())).getByRole('menuitemradio', { name: 'max' }))
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent('Restart cs-42 at max effort?')
    fireEvent.click(within(dialog).getByRole('button', { name: 'Restart' }))
    await waitFor(() => expect(api.resumeSession).toHaveBeenCalledWith(42, {
      model: 'opus', effort: 'max', permission_mode: 'auto',
    }))
  })

  it('cancelling the confirmation restarts nothing', async () => {
    setup()
    fireEvent.click(within(openMenu(modelChip())).getByRole('menuitemradio', { name: 'haiku' }))
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(api.stopSession).not.toHaveBeenCalled()
  })

  it('a stop that does not finish says so and resumes nothing', async () => {
    api.waitForCommand.mockResolvedValue({ id: 'c-stop', type: 'stop', status: 'expired', detail: null })
    setup()
    render(<RestartProbe />)
    fireEvent.click(within(openMenu(modelChip())).getByRole('menuitemradio', { name: 'sonnet' }))
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Restart' }))
    await waitFor(() => expect(screen.getByTestId('restart')).toHaveTextContent('studio is unreachable - not done'))
    expect(api.resumeSession).not.toHaveBeenCalled()
    // The chip is free again for another try.
    expect(modelChip()).toBeEnabled()
  })

  it('is enabled only while the session is idle or waiting', () => {
    const { rerender } = setup({ d: detail({ state: 'running' }) })
    expect(modelChip()).toBeDisabled()
    // The mode switch works during a turn.
    expect(modeChip()).toBeEnabled()
    rerender({}, detail({ state: 'idle' }))
    expect(modelChip()).toBeEnabled()
    rerender({}, detail({ state: 'needs_input', needs_input_kind: 'question' }))
    expect(modelChip()).toBeEnabled()
    rerender({}, detail({ state: 'starting' }))
    expect(modelChip()).toBeDisabled()
  })
})

describe('ModeModelChips - after a restart and in a race', () => {
  beforeEach(() => {
    api.stopSession.mockResolvedValue({ command_id: 'c-stop' })
    api.resumeSession.mockResolvedValue({ command_id: 'c-resume' })
    api.waitForCommand.mockResolvedValue({ id: 'c-stop', type: 'stop', status: 'done', detail: null })
    api.getSession.mockResolvedValue(detail({ state: 'ended' }))
  })

  it("shows the row's model as the next reply's until a reply on it arrives, and picking the old one asks", async () => {
    // Restarted opus -> sonnet: the row says sonnet, the transcript's last reply was opus.
    const { rerender } = setup({ d: detail({ model: 'sonnet' }), facts: { model: 'claude-opus-5-5' } })
    expect(modelChip()).toHaveAccessibleName(/^Model: sonnet \(next reply\)/)
    expect(modelChip()).toHaveTextContent('sonnet · next reply')
    fireEvent.click(within(openMenu(modelChip())).getByRole('menuitemradio', { name: 'opus' }))
    expect(await screen.findByRole('dialog')).toHaveTextContent('Restart cs-42 on opus?')
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    // The first reply on sonnet settles it.
    rerender({ model: 'claude-sonnet-5-5' })
    expect(modelChip()).toHaveAccessibleName('Model: sonnet, effort high')
  })

  it('an open restart dialog closes once the session starts working, and nothing is stopped', async () => {
    const waiting = detail({ state: 'needs_input', needs_input_kind: 'question' })
    const { rerender } = setup({ d: waiting })
    fireEvent.click(within(openMenu(modelChip())).getByRole('menuitemradio', { name: 'sonnet' }))
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
    rerender({}, detail({ state: 'running' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(screen.getByText('It started working - try again when it is idle')).toBeInTheDocument()
    expect(api.stopSession).not.toHaveBeenCalled()
  })

  it('the mode chip is off while a restart runs', async () => {
    let stop: (v: { command_id: string }) => void = () => {}
    api.stopSession.mockReturnValue(new Promise((resolve) => { stop = resolve }))
    setup()
    fireEvent.click(within(openMenu(modelChip())).getByRole('menuitemradio', { name: 'sonnet' }))
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Restart' }))
    await waitFor(() => expect(modelChip()).toHaveAttribute('aria-busy', 'true'))
    expect(modeChip()).toBeDisabled()
    await act(async () => { stop({ command_id: 'c-stop' }) })
    await waitFor(() => expect(api.resumeSession).toHaveBeenCalled())
  })
})

describe('ModeModelChips - the mode after a resume, a remount or on another device', () => {
  const START = '2026-11-24T10:00:00Z'
  const before = { permissionMode: 'manual', modeAt: '2026-11-24T09:59:00Z' }
  const ack = async (ws: FakeWebSocket, mode: string) => {
    ws.push({ t: 'ack', ack: modeFrames(ws).at(-1)!.ack, ok: true, mode })
    await waitFor(() => expect(modeChip()).not.toHaveAttribute('aria-busy'))
  }

  beforeEach(() => {
    api.stopSession.mockResolvedValue({ command_id: 'c-stop' })
    api.resumeSession.mockResolvedValue({ command_id: 'c-resume' })
    api.waitForCommand.mockResolvedValue({ id: 'c-stop', type: 'stop', status: 'done', detail: null })
    api.getSession.mockResolvedValue(detail({ state: 'ended' }))
  })

  it("a transcript mode from before the current start loses to the row's, and the next restart keeps the row's", async () => {
    // Resumed in auto; the transcript's newest mode is the manual from before.
    const resumed = detail({ permission_mode: 'auto', generation: 4, start_result_at: START })
    const { rerender } = setup({ d: resumed, facts: before })
    expect(modeChip()).toHaveAccessibleName('Permission mode: Auto')
    fireEvent.click(within(openMenu(modelChip())).getByRole('menuitemradio', { name: 'max' }))
    expect(await screen.findByRole('dialog')).toHaveTextContent('in Auto mode')
    fireEvent.click(within(screen.getByRole('dialog')).getByRole('button', { name: 'Restart' }))
    await waitFor(() => expect(api.resumeSession).toHaveBeenCalledWith(42, {
      model: 'opus', effort: 'max', permission_mode: 'auto',
    }))
    // The first prompt after the start carries the mode: the transcript's counts again.
    rerender({ permissionMode: 'plan', modeAt: '2026-11-24T10:02:00Z' }, resumed)
    expect(modeChip()).toHaveAccessibleName('Permission mode: Plan')
  })

  it("a Mac clock seconds ahead of core does not let a mode from before the start win", () => {
    // Written a moment before the restart, stamped 5 s after the start by a fast clock.
    const resumed = detail({ permission_mode: 'auto', generation: 4, start_result_at: START })
    const { rerender } = setup({ d: resumed, facts: { permissionMode: 'manual', modeAt: '2026-11-24T10:00:05Z' } })
    expect(modeChip()).toHaveAccessibleName('Permission mode: Auto')
    rerender({ permissionMode: 'manual', modeAt: '2026-11-24T10:00:30Z' }, resumed)
    expect(modeChip()).toHaveAccessibleName('Permission mode: Ask first')
  })

  it("while a resume is not confirmed yet the row's mode is shown", () => {
    setup({ d: detail({ permission_mode: 'auto', state: 'starting', start_result_at: null }), facts: before })
    expect(modeChip()).toHaveAccessibleName('Permission mode: Auto')
  })

  it('picking the mode the chip shows asks the Mac, and the chip takes its answer', async () => {
    // Switched to auto on another device: this one still reads manual.
    const { ws } = setup({ d: detail({ permission_mode: 'manual' }), facts: { permissionMode: 'manual' } })
    expect(modeChip()).toHaveAccessibleName('Permission mode: Ask first')
    pickMode('Ask first')
    expect(modeFrames(ws)).toEqual([{ t: 'mode', target: 'manual', ack: expect.any(String) }])
    await ack(ws, 'auto')
    expect(modeChip()).toHaveAccessibleName('Permission mode: Auto')
  })

  it('the acked mode outlives a remount of the composer for its session only, and ends with a restart', async () => {
    const facts = { permissionMode: 'manual', modeAt: '2026-11-24T10:01:00Z' }
    const { ws } = setup({ facts })
    pickMode('Plan')
    await ack(ws, 'plan')
    expect(modeChip()).toHaveAccessibleName('Permission mode: Plan')
    cleanup()
    FakeWebSocket.instances = []
    const again = setup({ facts })
    expect(modeChip()).toHaveAccessibleName('Permission mode: Plan')
    // A restart bumps the generation: the hold was for the session before it.
    again.rerender(facts, detail({ generation: 4 }))
    expect(modeChip()).toHaveAccessibleName('Permission mode: Ask first')
    cleanup()
    FakeWebSocket.instances = []
    setup({ d: detail({ id: 43 }), facts })
    expect(modeChip()).toHaveAccessibleName('Permission mode: Ask first')
  })

  it('a newer prompt with the same mode ends the hold', async () => {
    const { ws, rerender } = setup({ facts: { permissionMode: 'manual', modeAt: '2026-11-24T10:01:00Z' } })
    pickMode('Plan')
    await ack(ws, 'plan')
    // The next prompt says manual: the pane is really there.
    rerender({ permissionMode: 'manual', modeAt: '2026-11-24T10:03:00Z' })
    expect(modeChip()).toHaveAccessibleName('Permission mode: Ask first')
  })

  it('the acked mode outlives a remount of the Session screen, whose facts arrive after its first render', async () => {
    const facts: LiveFacts = { ...NO_FACTS, permissionMode: 'manual', modeAt: '2026-11-24T10:01:00Z' }
    /** The chat view's part: it publishes once its transcript has loaded. */
    function Chat({ loaded }: { loaded: LiveFacts | null }) {
      const publish = usePublishLiveFacts()
      useEffect(() => { if (loaded) publish(loaded) }, [loaded, publish])
      return null
    }
    const mount = () => {
      FakeWebSocket.instances = []
      const socket = openSessionSocket('42', { terminal: true, chat: false })
      const ws = FakeWebSocket.instances[0]
      ws.open()
      const tree = (loaded: LiveFacts | null) => (
        <LiveFactsProvider>
          <Chat loaded={loaded} />
          <ControlStrip socket={socket} detail={detail()} onAnswered={() => {}} features />
        </LiveFactsProvider>
      )
      const view = render(tree(null))
      ws.push({ t: 'claim', writer: true })
      return { ws, load: (loaded: LiveFacts) => view.rerender(tree(loaded)) }
    }
    const first = mount()
    first.load(facts)
    expect(modeChip()).toHaveAccessibleName('Permission mode: Ask first')
    pickMode('Plan')
    await ack(first.ws, 'plan')
    expect(modeChip()).toHaveAccessibleName('Permission mode: Plan')
    cleanup()
    // Back to the session: a new provider, NO_FACTS until the transcript loads.
    const again = mount()
    expect(modeChip()).toHaveAccessibleName('Permission mode: Plan')
    again.load(facts)
    expect(modeChip()).toHaveAccessibleName('Permission mode: Plan')
    // A newer prompt still ends it.
    again.load({ ...facts, modeAt: '2026-11-24T10:03:00Z' })
    expect(modeChip()).toHaveAccessibleName('Permission mode: Ask first')
  })
})

describe('ModeModelChips - where they show', () => {
  it('both are absent below agent 0.4.0', () => {
    setup({ features: false })
    expect(screen.getByLabelText('Message')).toBeInTheDocument()
    expect(screen.queryByRole('button', { name: /^Permission mode:/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /^Model:/ })).toBeNull()
  })

  it('both are absent for an external session', () => {
    setup({ d: detail({ origin: 'external' }) })
    expect(screen.queryByRole('button', { name: /^Permission mode:/ })).toBeNull()
    expect(screen.queryByRole('button', { name: /^Model:/ })).toBeNull()
  })

  it('the writer gets the gauge in the action row, beside the chips', () => {
    setup({ facts: { contextTokens: 150_000, model: 'claude-sonnet-4-5' } })
    expect(screen.getByText('Context about 75% used (150k of 200k tokens, estimate)')).toBeInTheDocument()
  })
})
