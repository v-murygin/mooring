import { describe, expect, it } from 'vitest'

import { AGENT_FEATURES_VERSION, FORK_AT_VERSION, supportsFeatures } from './agentVersion'

describe('supportsFeatures', () => {
  it('hides live features below 0.4.0', () => {
    expect(AGENT_FEATURES_VERSION).toBe('0.4.0')
    expect(supportsFeatures('0.3.9')).toBe(false)
    expect(supportsFeatures('0.4.0')).toBe(true)
    expect(supportsFeatures(null)).toBe(false)
    expect(supportsFeatures('0.10.0')).toBe(true)
  })

  it('compares numbers, not text, and treats the unreadable as old', () => {
    expect(supportsFeatures('0.3.1')).toBe(false)
    expect(supportsFeatures('0.4.1')).toBe(true)
    expect(supportsFeatures('1.0.0')).toBe(true)
    expect(supportsFeatures('0.4.0-rc1')).toBe(true)
    expect(supportsFeatures(undefined)).toBe(false)
    expect(supportsFeatures('')).toBe(false)
    expect(supportsFeatures('dev')).toBe(false)
  })

  it('Fork from here needs 0.8.0', () => {
    expect(FORK_AT_VERSION).toBe('0.8.0')
    expect(supportsFeatures('0.7.9', FORK_AT_VERSION)).toBe(false)
    expect(supportsFeatures('0.7.0', FORK_AT_VERSION)).toBe(false)
    expect(supportsFeatures('0.8.0', FORK_AT_VERSION)).toBe(true)
    expect(supportsFeatures('0.10.0', FORK_AT_VERSION)).toBe(true)
    expect(supportsFeatures(null, FORK_AT_VERSION)).toBe(false)
  })
})
