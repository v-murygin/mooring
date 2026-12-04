import { describe, expect, it } from 'vitest'

import { reachable, reachWord } from './machines'

describe('reach', () => {
  it('a Power Nap beat is online but not reachable', () => {
    expect(reachable({ online: true, asleep: true })).toBe(false)
    expect(reachWord({ online: true, asleep: true })).toBe('asleep')
  })
  it('online, asleep and offline read as such', () => {
    expect(reachWord({ online: true })).toBe('online')
    expect(reachWord({ online: false, asleep: true })).toBe('asleep')
    expect(reachWord({ online: false })).toBe('offline')
    expect(reachable({ online: true, asleep: false })).toBe(true)
  })
})
