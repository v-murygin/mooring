import { describe, expect, it } from 'vitest'

import {
  accountsOf, agentEntry, agentLabel, agentsOf, can, canSession, defaultMode, gatesWarning, hasAccountChoice, modesOf, showsAccountChoice,
  modeWord, offLine, signInLine, startable,
} from './agents'

const CLAUDE_CAPS = {
  live_mode: true, live_model: true, live_effort: false, questions: true, plan_mode: true, resume: true,
  fork: true, fork_at: true, chosen_session_id: true, gates_commands: true, usage_windows: true,
  slash_commands: true, continue_on_mac: true,
}
const CODEX_CAPS = { ...CLAUDE_CAPS, live_effort: true, plan_mode: false, fork_at: false, chosen_session_id: false, slash_commands: false }

const machine = {
  agents: [
    {
      agent: 'claude', version: '2.1.0', signed_in: true, default_model: 'opus',
      models: [{ value: 'opus', label: 'Opus', efforts: ['low', 'high'] }],
      modes: ['full', 'ask', 'auto_edit', 'plan', 'auto', 'allowed_only'],
      capabilities: CLAUDE_CAPS,
      min_version: null, below_min: false,
    },
    {
      agent: 'codex', version: '0.151.0', signed_in: false, default_model: 'gpt-5.5-codex',
      models: [{ value: 'gpt-5.5-codex', label: 'GPT-5.5 Codex', efforts: ['low', 'medium', 'high'] }],
      modes: ['ask', 'auto_edit', 'allowed_only', 'full'],
      capabilities: CODEX_CAPS,
      min_version: null, below_min: false,
    },
  ],
  accounts: [
    { agent: 'claude', id: 1, label: 'work', active: true, signed_in: true, usage: null },
    { agent: 'claude', id: 2, label: 'home', active: false, signed_in: true, usage: null },
    { agent: 'codex', id: 1, label: 'me@example.com', active: true, signed_in: false, usage: null },
  ],
}

describe('agents', () => {
  it("lists the Mac's agents in its order and finds one by name", () => {
    expect(agentsOf(machine).map((a) => a.agent)).toEqual(['claude', 'codex'])
    expect(agentEntry(machine, 'codex')?.version).toBe('0.151.0')
    expect(agentEntry(machine, 'hermes')).toBeNull()
    expect(agentsOf(null)).toEqual([])
    expect(agentsOf({ agents: null })).toEqual([])
  })

  it("gives an entry's modes in Mooring's order, none without an entry", () => {
    expect(modesOf(agentEntry(machine, 'claude'))).toEqual(['ask', 'auto_edit', 'plan', 'auto', 'allowed_only', 'full'])
    expect(modesOf(agentEntry(machine, 'codex'))).toEqual(['ask', 'auto_edit', 'allowed_only', 'full'])
    expect(modesOf(null)).toEqual([])
  })

  it('reads a flag from an entry or a session; a flag left out or unknown capabilities read as false', () => {
    expect(can(agentEntry(machine, 'codex'), 'live_effort')).toBe(true)
    expect(can(agentEntry(machine, 'codex'), 'plan_mode')).toBe(false)
    expect(can({ capabilities: { fork_at: true } }, 'fork_at')).toBe(true)
    expect(can({ capabilities: { fork_at: true } }, 'continue_on_mac')).toBe(false)
    expect(can({ capabilities: null }, 'resume')).toBe(false)
    expect(can(null, 'resume')).toBe(false)
    // a session that has not identified yet reads its agent's capabilities on the Mac
    expect(canSession({ agent: 'codex', capabilities: null }, machine, 'live_effort')).toBe(true)
    expect(canSession({ agent: 'codex' }, machine, 'plan_mode')).toBe(false)
    expect(canSession({ agent: 'codex', capabilities: { plan_mode: true } }, machine, 'plan_mode')).toBe(true)
    expect(canSession({ agent: 'codex', capabilities: null }, null, 'live_effort')).toBe(false)
  })

  it('has an account choice only with two or more accounts of the agent', () => {
    expect(hasAccountChoice(machine, 'claude')).toBe(true)
    expect(hasAccountChoice(machine, 'codex')).toBe(false)
    expect(hasAccountChoice(machine, 'hermes')).toBe(false)
    const codexTwo = { accounts: [
      { agent: 'codex', id: 1, label: 'a', active: true, signed_in: true, usage: null },
      { agent: 'codex', id: 2, label: 'b', active: false, signed_in: true, usage: null },
    ] }
    expect(hasAccountChoice(codexTwo, 'codex')).toBe(true)
    expect(hasAccountChoice(null, 'claude')).toBe(false)
  })

  it('shows the account choice with a choice, or while a pin names an account the Mac no longer has', () => {
    expect(showsAccountChoice(machine, 'claude', null)).toBe(true)
    expect(showsAccountChoice(machine, 'codex', null)).toBe(false)
    expect(showsAccountChoice(machine, 'codex', 1)).toBe(false)
    expect(showsAccountChoice(machine, 'codex', 2)).toBe(true)
    expect(showsAccountChoice(machine, 'hermes', 1)).toBe(true)
    expect(showsAccountChoice(null, 'claude', null)).toBe(false)
  })

  it("lists one agent's accounts", () => {
    expect(accountsOf(machine, 'claude').map((a) => a.id)).toEqual([1, 2])
    expect(accountsOf(machine, 'codex').map((a) => a.label)).toEqual(['me@example.com'])
    expect(accountsOf(machine, 'hermes')).toEqual([])
    expect(accountsOf({ accounts: null }, 'claude')).toEqual([])
  })

  it('names the five agents and any other by its own name', () => {
    expect(['claude', 'codex', 'hermes', 'agy', 'opencode'].map((a) => agentLabel(a)))
      .toEqual(['Claude', 'Codex', 'Hermes', 'Antigravity', 'OpenCode'])
    expect(agentLabel('newcomer')).toBe('newcomer')
    // an agent the owner added goes by the label its Mac reported
    expect(agentLabel('goose', { label: 'Goose' })).toBe('Goose')
  })

  it('starts only an agent that is on, signed in and new enough', () => {
    const base = { ...machine.agents[0], signed_in: true, below_min: false }
    expect(startable(base)).toBe(true)
    expect(startable({ ...base, enabled: true })).toBe(true)
    expect(startable({ ...base, enabled: false })).toBe(false)
    expect(startable({ ...base, signed_in: false })).toBe(false)
    expect(startable({ ...base, below_min: true })).toBe(false)
    expect(offLine('hermes', null, 'MacBook'))
      .toBe("Hermes is off on MacBook - turn it on in Mooring's Agents settings")
  })

  it("has each agent's sign-in line, none for an unknown one", () => {
    expect(signInLine('codex')).toBe('codex login')
    expect(signInLine('newcomer')).toBeNull()
  })

  it('starts Claude on auto and any other agent on ask, else on its first mode', () => {
    expect(defaultMode('claude', agentEntry(machine, 'claude'))).toBe('auto')
    expect(defaultMode('codex', agentEntry(machine, 'codex'))).toBe('ask')
    expect(defaultMode('hermes', { modes: ['auto_edit', 'full'] })).toBe('auto_edit')
    // a Mac that has not reported its agents: the agent's own default
    expect(defaultMode('claude', null)).toBe('auto')
    expect(defaultMode('codex', null)).toBe('ask')
  })

  it('warns for an agent that runs commands without asking, from known capabilities only', () => {
    expect(gatesWarning('hermes', { gates_commands: false })).toBe('Hermes runs shell commands without asking, in every mode')
    expect(gatesWarning('hermes', {})).toBe('Hermes runs shell commands without asking, in every mode')
    expect(gatesWarning('codex', CODEX_CAPS)).toBeNull()
    expect(gatesWarning('hermes', null)).toBeNull()
  })

  it('names modes by edit approval for an agent whose modes gate only edits', () => {
    expect(modeWord('ask', { ...CLAUDE_CAPS, gates_commands: false })).toBe('Ask before edits')
    expect(modeWord('full', { ...CLAUDE_CAPS, gates_commands: false })).toBe('Edit without asking')
    expect(modeWord('ask', CLAUDE_CAPS)).not.toBe('Ask before edits')
    expect(modeWord('ask', null)).not.toBe('Ask before edits')
  })
})
