import { describe, expect, it } from 'vitest'

import { defaultModel, effortsFor, fitEffort, modelsFor } from './agentModels'

const machine = {
  agents: [{
    agent: 'claude', version: '2.1.0', signed_in: true, default_model: 'sonnet',
    models: [
      { value: 'opus', label: 'Opus', efforts: ['low', 'medium', 'high', 'max'] },
      { value: 'sonnet', label: 'Sonnet', efforts: ['low', 'high'] },
      { value: 'haiku', label: 'Haiku', efforts: [] },
    ],
  }],
}

describe('agentModels', () => {
  it("lists the models the Mac reported for the agent", () => {
    expect(modelsFor(machine, 'claude').map((m) => m.value)).toEqual(['opus', 'sonnet', 'haiku'])
    expect(modelsFor(machine, 'claude')[0].label).toBe('Opus')
  })

  it("gives a model's own efforts, and none for a model without any or one not listed", () => {
    expect(effortsFor(machine, 'claude', 'sonnet')).toEqual(['low', 'high'])
    expect(effortsFor(machine, 'claude', 'haiku')).toEqual([])
    expect(effortsFor(machine, 'claude', 'fable')).toEqual([])
  })

  it("the default model is the Mac's, else its first model", () => {
    expect(defaultModel(machine, 'claude')).toBe('sonnet')
    const noDefault = { agents: [{ ...machine.agents[0], default_model: null }] }
    expect(defaultModel(noDefault, 'claude')).toBe('opus')
  })

  it('an unknown agent, a machine with no report and no machine give none', () => {
    expect(modelsFor(machine, 'codex')).toEqual([])
    expect(effortsFor(machine, 'codex', 'opus')).toEqual([])
    expect(defaultModel(machine, 'codex')).toBeNull()
    expect(modelsFor({ agents: null }, 'claude')).toEqual([])
    expect(modelsFor({}, 'claude')).toEqual([])
    expect(modelsFor(null, 'claude')).toEqual([])
  })

  it('fits an effort into a list: kept when listed, else high, else the strongest at or below high, else the first; any with no list', () => {
    expect(fitEffort(['low', 'high', 'max'], 'max')).toBe('max')
    expect(fitEffort(['low', 'high', 'max'], 'xhigh')).toBe('high')
    expect(fitEffort(['low', 'medium'], 'xhigh')).toBe('medium')
    expect(fitEffort(['low', 'medium', 'max'], 'xhigh')).toBe('medium')
    expect(fitEffort(['max', 'low', 'medium'], 'xhigh')).toBe('medium')
    expect(fitEffort(['xhigh', 'max'], 'low')).toBe('xhigh')
    expect(fitEffort([], 'xhigh')).toBe('xhigh')
  })
})
