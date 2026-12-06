import { describe, expect, it } from 'vitest'

import { contextWindow } from './contextWindow'

describe('contextWindow', () => {
  it('is 1M for every allowlisted model id', () => {
    for (const id of ['claude-opus-5-5', 'claude-fable-5-2', 'claude-sonnet-5-5', 'claude-haiku-5-5']) {
      expect(contextWindow(id, null)).toBe(1_000_000)
    }
  })

  it('is 1M when the row model ends with [1m], whatever the live id', () => {
    expect(contextWindow('claude-sonnet-4-5', 'sonnet[1m]')).toBe(1_000_000)
    expect(contextWindow(null, 'opus[1m]')).toBe(1_000_000)
    expect(contextWindow('claude-sonnet-4-5[1m]', null)).toBe(1_000_000)
  })

  it('defaults to 200k for an id it does not know', () => {
    expect(contextWindow('claude-sonnet-4-5', 'sonnet')).toBe(200_000)
    expect(contextWindow(null, null)).toBe(200_000)
  })
})
