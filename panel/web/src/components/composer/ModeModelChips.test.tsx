import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest'
import { act, cleanup, fireEvent, render, screen, waitFor, within } from '@testing-library/react'

import type { Machine } from '@/api/machines'
import type { SessionDetail } from '@/api/sessions'

import { LiveFactsContext, NO_FACTS, type LiveFacts } from '@/chat/derive'
import { ControlStrip } from '@/components/ControlStrip'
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

const EFFORTS = ['low', 'medium', 'high', 'xhigh', 'max']
const CLAUDE_CAPS = {
  live_mode: true, live_model: true, live_effort: false, questions: true, plan_mode: true, resume: true,
  fork: true, fork_at: true, chosen_session_id: true, gates_commands: true, usage_windows: true,
  slash_commands: true, continue_on_mac: true,
}
const CODEX_CAPS = { ...CLAUDE_CAPS, live_effort: true, plan_mode: true, fork_at: false, chosen_session_id: false }
const MACHINE: Machine = {
  id: 2, name: 'studio', online: true, last_seen_at: null, agent_version: '0.12.0', cswap_version: null,
  roots: null, accounts: null, recent_folders: null, has_watchdog: false, non_ended_sessions: 1,
  agents: [{
    agent: 'claude', version: '2.1.0', signed_in: true, default_model: 'opus',
    models: [
      { value: 'opus', label: 'Opus', efforts: EFFORTS },
      { value: 'sonnet', label: 'Sonnet', efforts: EFFORTS },
      { value: 'haiku', label: 'Haiku', efforts: [] },
    ],
    modes: ['ask', 'auto_edit', 'plan', 'auto', 'allowed_only', 'full'],
    capabilities: CLAUDE_CAPS,
    min_version: null, below_min: false,
  }, {
    agent: 'codex', version: '0.151.0', signed_in: true, default_model: 'gpt-5.5-codex',
    models: [{ value: 'gpt-5.5-codex', label: 'GPT-5.5 Codex', efforts: ['low', 'medium', 'high'] }],
    modes: ['ask', 'auto_edit', 'plan', 'allowed_only', 'full'],
    capabilities: CODEX_CAPS,
    min_version: null, below_min: false,
  }],
}

function detail(over: Partial<SessionDetail['session']> = {}): SessionDetail {
  return {
    session: {
      id: 42, machine_id: 2, machine_name: 'studio', online: true, account: null, origin: 'platform',
      title: 'Fix it', cwd: '/Users/me/app', model: 'opus', effort: 'high', permission_mode: 'auto',
      state: 'idle', display_state: 'idle', needs_input_kind: null, markers: [], agent: 'claude',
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
})

/** What the Session frame reads from the restart store (it says it under its header). */
function RestartProbe() {
  const { busy, outcome } = useModelRestart(42)
  return <p data-testid="restart">{busy ?? outcome ?? ''}</p>
}

/** The real composer on the real socket. */
function setup({ d = detail(), facts = NO_FACTS, features = true, machine = MACHINE }: {
  d?: SessionDetail; facts?: Partial<LiveFacts>; features?: boolean; machine?: Machine
} = {}) {
  const socket = openSessionSocket('42', { chat: false })
  const ws = FakeWebSocket.instances[0]
  ws.open()
  const tree = (dd: SessionDetail) => (
    <LiveFactsContext.Provider value={{ ...NO_FACTS, ...facts }}>
      <ControlStrip socket={socket} detail={dd} onAnswered={() => {}} features={features} machine={machine} />
    </LiveFactsContext.Provider>
  )
  const view = render(tree(d))
  return { ws, rerender: (dd: SessionDetail) => view.rerender(tree(dd)) }
}

const modeChip = () => screen.getByRole('button', { name: /^Permission mode:/ })
const modelChip = () => screen.getByRole('button', { name: /^Model:/ })
const framesOf = (ws: FakeWebSocket, t: string) => ws.sent.filter((f) => f.t === t)

function openMenu(chip: HTMLElement) {
  fireEvent.keyDown(chip, { key: 'Enter' })
  return screen.getByRole('menu')
}

describe('ModeModelChips - mode', () => {
  it.each([
    ['ask', 'Ask'], ['auto_edit', 'Auto edit'], ['plan', 'Plan'], ['auto', 'Auto'],
    ['allowed_only', 'Allowed only'], ['full', 'Full access'],
  ])("the row's %s reads %s", (mode, label) => {
    setup({ d: detail({ permission_mode: mode }) })
    expect(modeChip()).toHaveAccessibleName(`Permission mode: ${label}`)
  })

  it('offers the six modes, and a pick sends one mode frame', async () => {
    const { ws, rerender } = setup()
    const menu = openMenu(modeChip())
    expect(within(menu).getAllByRole('menuitemradio').map((i) => i.textContent))
      .toEqual(['Ask', 'Auto edit', 'Plan', 'Auto', 'Allowed only', 'Full access'])
    fireEvent.click(within(menu).getByRole('menuitemradio', { name: 'Plan' }))
    expect(framesOf(ws, 'mode')).toEqual([expect.objectContaining({ t: 'mode', mode: 'plan' })])
    // Shown at once while the Mac answers.
    expect(modeChip()).toHaveAccessibleName('Permission mode: Plan')
    ws.push({ t: 'ack', ack: framesOf(ws, 'mode')[0].ack, ok: true })
    rerender(detail({ permission_mode: 'plan' }))
    expect(modeChip()).toHaveAccessibleName('Permission mode: Plan')
    expect(screen.queryByRole('alert')).toBeNull()
  })

  it('an ack that says next_turn marks the chip until the row shows the pick', async () => {
    const { ws, rerender } = setup()
    fireEvent.click(within(openMenu(modeChip())).getByRole('menuitemradio', { name: 'Plan' }))
    ws.push({ t: 'ack', ack: framesOf(ws, 'mode')[0].ack, ok: true, next_turn: true })
    await waitFor(() => expect(modeChip()).toHaveAccessibleName('Permission mode: Plan, takes effect next turn'))
    expect(modeChip()).toHaveAttribute('title', 'Takes effect next turn')
    expect(modeChip()).toHaveTextContent('next turn')
    rerender(detail({ permission_mode: 'plan' }))
    expect(modeChip()).toHaveAccessibleName('Permission mode: Plan')
    expect(modeChip()).not.toHaveTextContent('next turn')
  })

  it('an ack without next_turn marks nothing', async () => {
    const { ws } = setup()
    fireEvent.click(within(openMenu(modeChip())).getByRole('menuitemradio', { name: 'Plan' }))
    ws.push({ t: 'ack', ack: framesOf(ws, 'mode')[0].ack, ok: true })
    await waitFor(() => expect(modeChip()).toHaveAccessibleName('Permission mode: Plan'))
    expect(modeChip()).not.toHaveTextContent('next turn')
  })

  it('a mode the Mac forbids says so and the chip goes back', async () => {
    const { ws } = setup()
    fireEvent.click(within(openMenu(modeChip())).getByRole('menuitemradio', { name: 'Full access' }))
    ws.push({ t: 'ack', ack: framesOf(ws, 'mode')[0].ack, ok: false, reason: 'forbidden' })
    expect(await screen.findByText('Not allowed on studio')).toBeInTheDocument()
    expect(modeChip()).toHaveAccessibleName('Permission mode: Auto')
  })

  it.each([
    ['bad_mode', 'Not a mode Mooring knows'],
    ['refused', 'Claude did not take the change'],
    ['start_only', 'Claude keeps its mode for the session - start a new one in another mode'],
    ['busy', 'Claude is still starting - try again in a moment'],
    ['stale', 'Not changed - Claude stopped before it answered'],
    ['offline', 'Not changed - studio is offline'],
    ['not_mapped', 'Not changed - the agent does not know this session'],
    ['bad_frame', 'Not changed - the panel sent a value the Mac does not take'],
    ['something_new', 'Not confirmed - check the chip again in a moment'],
  ])('a mode refused as %s says "%s" and the chip goes back', async (reason, words) => {
    const { ws } = setup()
    fireEvent.click(within(openMenu(modeChip())).getByRole('menuitemradio', { name: 'Plan' }))
    ws.push({ t: 'ack', ack: framesOf(ws, 'mode')[0].ack, ok: false, reason })
    expect(await screen.findByText(words)).toBeInTheDocument()
    expect(modeChip()).toHaveAccessibleName('Permission mode: Auto')
  })

  it('warns in the mode menu for an agent that runs commands without asking', () => {
    const hermes = {
      agent: 'hermes', version: '0.23.4', signed_in: true, default_model: 'm', models: [{ value: 'm', label: 'M', efforts: [] }],
      modes: ['ask', 'auto_edit', 'full'], capabilities: { ...CLAUDE_CAPS, gates_commands: false },
      min_version: null, below_min: false,
    }
    setup({ d: detail({ agent: 'hermes', model: 'm', permission_mode: 'ask' }), machine: { ...MACHINE, agents: [hermes] } })
    expect(within(openMenu(modeChip())).getByText('Hermes runs shell commands without asking, in every mode'))
      .toBeInTheDocument()
    cleanup()
    FakeWebSocket.instances = []
    setup()
    expect(within(openMenu(modeChip())).queryByText(/runs shell commands without asking/)).toBeNull()
  })

  it('goes with the box while the Mac is offline', () => {
    const { ws } = setup()
    ws.push({ t: 'agent', online: false })
    expect(screen.queryByRole('button', { name: /^Permission mode:/ })).toBeNull()
  })
})

describe('ModeModelChips - model', () => {
  beforeEach(() => {
    api.stopSession.mockResolvedValue({ command_id: 'c-stop' })
    api.resumeSession.mockResolvedValue({ command_id: 'c-resume' })
    api.waitForCommand.mockResolvedValue({ id: 'c-stop', type: 'stop', status: 'done', detail: null })
    api.getSession.mockResolvedValue(detail({ state: 'ended' }))
  })

  it("shows the row's model by the Mac's label, and the Mac's models in the menu", () => {
    setup()
    expect(modelChip()).toHaveAccessibleName('Model: Opus, effort High')
    const menu = openMenu(modelChip())
    const items = within(menu).getAllByRole('menuitemradio').map((i) => i.textContent)
    expect(items).toEqual(['Opus', 'Sonnet', 'Haiku', 'Low', 'Medium', 'High', 'Extra high', 'Max'])
  })

  it('a model ack that says next_turn marks the model chip', async () => {
    const { ws } = setup({ d: detail({ state: 'running' }) })
    fireEvent.click(within(openMenu(modelChip())).getByRole('menuitemradio', { name: 'Sonnet' }))
    ws.push({ t: 'ack', ack: framesOf(ws, 'model')[0].ack, ok: true, next_turn: true })
    await waitFor(() => expect(modelChip()).toHaveAccessibleName(/^Model: Sonnet.*takes effect next turn$/))
    expect(modelChip()).toHaveTextContent('next turn')
  })

  it('a model pick sends one model frame with no confirmation and no restart', async () => {
    const { ws, rerender } = setup({ d: detail({ state: 'running' }) })
    // A draft in the box stays a draft.
    fireEvent.change(screen.getByLabelText('Message'), { target: { value: 'half typed' } })
    fireEvent.click(within(openMenu(modelChip())).getByRole('menuitemradio', { name: 'Sonnet' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(framesOf(ws, 'model')).toEqual([expect.objectContaining({ t: 'model', model: 'sonnet' })])
    expect(modelChip()).toHaveAccessibleName(/^Model: Sonnet/)
    ws.push({ t: 'ack', ack: framesOf(ws, 'model')[0].ack, ok: true })
    rerender(detail({ state: 'running', model: 'sonnet' }))
    expect(modelChip()).toHaveAccessibleName(/^Model: Sonnet/)
    expect(api.stopSession).not.toHaveBeenCalled()
    expect(framesOf(ws, 'prompt')).toEqual([])
    expect(screen.getByLabelText('Message')).toHaveValue('half typed')
  })

  it("a model the Mac does not offer is refused with the Mac's words", async () => {
    const { ws } = setup()
    fireEvent.click(within(openMenu(modelChip())).getByRole('menuitemradio', { name: 'Haiku' }))
    ws.push({ t: 'ack', ack: framesOf(ws, 'model')[0].ack, ok: false, reason: 'unknown_model' })
    expect(await screen.findByText('studio does not offer haiku')).toBeInTheDocument()
    expect(modelChip()).toHaveAccessibleName(/^Model: Opus/)
  })

  it('a model outside the list shows checked as its own value', () => {
    setup({ d: detail({ model: 'sonnet[1m]' }) })
    const menu = openMenu(modelChip())
    expect(within(menu).getByRole('menuitemradio', { name: 'sonnet[1m]' })).toHaveAttribute('aria-checked', 'true')
  })

  it('a model without efforts lists none', () => {
    setup({ d: detail({ model: 'haiku' }) })
    const menu = openMenu(modelChip())
    expect(within(menu).queryByRole('menuitemradio', { name: 'Max' })).toBeNull()
  })

  it('an effort pick asks to restart, and restarts with the current model', async () => {
    setup({ d: detail({ permission_mode: 'plan' }) })
    fireEvent.click(within(openMenu(modelChip())).getByRole('menuitemradio', { name: 'Max' }))
    const dialog = await screen.findByRole('dialog')
    expect(dialog).toHaveTextContent('Restart cs-42 at Max effort?')
    expect(api.stopSession).not.toHaveBeenCalled()
    fireEvent.click(within(dialog).getByRole('button', { name: 'Restart' }))
    await waitFor(() => expect(api.resumeSession).toHaveBeenCalledWith(42, {
      model: 'opus', effort: 'max', permission_mode: 'plan',
    }))
    expect(api.stopSession).toHaveBeenCalledWith(42)
    // Resumed only once the row had ended.
    expect(api.getSession.mock.invocationCallOrder[0]).toBeLessThan(api.resumeSession.mock.invocationCallOrder[0])
  })

  it('cancelling the confirmation restarts nothing', async () => {
    setup()
    fireEvent.click(within(openMenu(modelChip())).getByRole('menuitemradio', { name: 'Low' }))
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Cancel' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(api.stopSession).not.toHaveBeenCalled()
  })

  it('a stop that does not finish says so and resumes nothing', async () => {
    api.waitForCommand.mockResolvedValue({ id: 'c-stop', type: 'stop', status: 'expired', detail: null })
    setup()
    render(<RestartProbe />)
    fireEvent.click(within(openMenu(modelChip())).getByRole('menuitemradio', { name: 'Max' }))
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Restart' }))
    await waitFor(() => expect(screen.getByTestId('restart')).toHaveTextContent('studio is unreachable - not done'))
    expect(api.resumeSession).not.toHaveBeenCalled()
    expect(modelChip()).toBeEnabled()
  })

  it('the effort choices restart only while the session is idle or waiting', () => {
    const { rerender } = setup({ d: detail({ state: 'running' }) })
    expect(modelChip()).toBeEnabled()
    expect(within(openMenu(modelChip())).getByRole('menuitemradio', { name: 'Max' })).toHaveAttribute('aria-disabled', 'true')
    fireEvent.keyDown(screen.getByRole('menu'), { key: 'Escape' })
    rerender(detail({ state: 'idle' }))
    expect(within(openMenu(modelChip())).getByRole('menuitemradio', { name: 'Max' })).not.toHaveAttribute('aria-disabled')
  })

  it('an open restart dialog closes once the session starts working, and nothing is stopped', async () => {
    const { rerender } = setup({ d: detail({ state: 'needs_input', needs_input_kind: 'question' }) })
    fireEvent.click(within(openMenu(modelChip())).getByRole('menuitemradio', { name: 'Max' }))
    expect(await screen.findByRole('dialog')).toBeInTheDocument()
    rerender(detail({ state: 'running' }))
    await waitFor(() => expect(screen.queryByRole('dialog')).toBeNull())
    expect(screen.getByText('It started working - try again when it is idle')).toBeInTheDocument()
    expect(api.stopSession).not.toHaveBeenCalled()
  })

  it('the model and mode chips are busy and disabled while a restart runs', async () => {
    let stop: (v: { command_id: string }) => void = () => {}
    api.stopSession.mockReturnValue(new Promise((resolve) => { stop = resolve }))
    setup()
    expect(modeChip()).toBeEnabled()
    fireEvent.click(within(openMenu(modelChip())).getByRole('menuitemradio', { name: 'Max' }))
    fireEvent.click(within(await screen.findByRole('dialog')).getByRole('button', { name: 'Restart' }))
    await waitFor(() => expect(modelChip()).toHaveAttribute('aria-busy', 'true'))
    expect(modeChip()).toBeDisabled()
    await act(async () => { stop({ command_id: 'c-stop' }) })
    await waitFor(() => expect(api.resumeSession).toHaveBeenCalled())
  })
})

describe('ModeModelChips - where they show', () => {
  it('a Codex session changes its effort live: one model frame with the effort, no restart dialog', async () => {
    const { ws, rerender } = setup({
      d: detail({ agent: 'codex', model: 'gpt-5.5-codex', effort: 'high', permission_mode: 'ask', capabilities: CODEX_CAPS }),
    })
    expect(modelChip()).toHaveAccessibleName('Model: GPT-5.5 Codex, effort High')
    const menu = openMenu(modelChip())
    expect(within(menu).queryByText(/restarts the session/)).toBeNull()
    fireEvent.click(within(menu).getByRole('menuitemradio', { name: 'Low' }))
    expect(screen.queryByRole('dialog')).toBeNull()
    expect(framesOf(ws, 'model')).toEqual([{ t: 'model', model: 'gpt-5.5-codex', effort: 'low', ack: expect.any(String) }])
    // the pick shows until the row says it
    expect(modelChip()).toHaveAccessibleName('Model: GPT-5.5 Codex, effort Low')
    ws.push({ t: 'ack', ack: framesOf(ws, 'model')[0].ack, ok: true, next_turn: true })
    rerender(detail({ agent: 'codex', model: 'gpt-5.5-codex', effort: 'low', permission_mode: 'ask', capabilities: CODEX_CAPS }))
    expect(modelChip()).toHaveAccessibleName('Model: GPT-5.5 Codex, effort Low')
    expect(api.stopSession).not.toHaveBeenCalled()
  })

  it('a refused live effort goes back and says why', async () => {
    const { ws } = setup({
      d: detail({ agent: 'codex', model: 'gpt-5.5-codex', effort: 'high', permission_mode: 'ask', capabilities: CODEX_CAPS }),
    })
    fireEvent.click(within(openMenu(modelChip())).getByRole('menuitemradio', { name: 'Medium' }))
    ws.push({ t: 'ack', ack: framesOf(ws, 'model')[0].ack, ok: false, reason: 'bad_effort' })
    await waitFor(() => expect(modelChip()).toHaveAccessibleName('Model: GPT-5.5 Codex, effort High'))
    expect(screen.getByText('studio does not offer medium effort for GPT-5.5 Codex')).toBeInTheDocument()
  })

  it("a Codex session's mode menu has the agent's modes, Plan among them", () => {
    setup({ d: detail({ agent: 'codex', model: 'gpt-5.5-codex', permission_mode: 'ask', capabilities: CODEX_CAPS }) })
    const menu = openMenu(modeChip())
    expect(within(menu).getAllByRole('menuitemradio').map((i) => i.textContent))
      .toEqual(['Ask', 'Auto edit', 'Plan', 'Allowed only', 'Full access'])
  })

  it('no Plan without plan_mode, even when the Mac lists the mode', () => {
    setup({ d: detail({ capabilities: { ...CLAUDE_CAPS, plan_mode: false } }) })
    const menu = openMenu(modeChip())
    expect(within(menu).queryByRole('menuitemradio', { name: 'Plan' })).toBeNull()
  })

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

  it('the gauge sits in the action row, beside the chips', () => {
    setup({ facts: { contextTokens: 150_000, model: 'claude-sonnet-4-5' } })
    expect(screen.getByText('Context about 75% used (150k of 200k tokens, estimate)')).toBeInTheDocument()
  })
})
