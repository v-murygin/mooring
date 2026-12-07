import { describe, expect, it } from 'vitest'

import { defaultModel, effortLabel, effortsFor, fitEffort, modelsFor, splitOlder } from './agentModels'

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

  it('leaves the Default alias out while the Mac names the model it stands for', () => {
    const models = [{ value: 'default', label: 'Default', efforts: [] }, { value: 'opus', label: 'Opus', efforts: [] }]
    const twin = { agents: [{ ...machine.agents[0], default_model: 'opus', models }] }
    expect(modelsFor(twin, 'claude').map((m) => m.value)).toEqual(['opus'])
    const alone = { agents: [{ ...machine.agents[0], default_model: 'default', models }] }
    expect(modelsFor(alone, 'claude').map((m) => m.value)).toEqual(['default', 'opus'])
  })

  it('folds older versions of a family away and keeps the newest and unversioned ones', () => {
    const labels = ['Opus', 'Opus 5.5', 'Fable 5.1', 'Opus 4.8', 'Fable 5.2', 'Sonnet 4.6', 'GPT-6.2 Sol']
    const { current, older } = splitOlder(labels.map((label) => ({ label })))
    expect(current.map((m) => m.label)).toEqual(['Opus', 'Opus 5.5', 'Fable 5.2', 'Sonnet 4.6', 'GPT-6.2 Sol'])
    expect(older.map((m) => m.label)).toEqual(['Fable 5.1', 'Opus 4.8'])
  })

  it('names effort levels in words, and an unknown one as it is', () => {
    expect(['low', 'xhigh', 'max'].map(effortLabel)).toEqual(['Low', 'Extra high', 'Max'])
    expect(effortLabel('turbo')).toBe('turbo')
  })
})
