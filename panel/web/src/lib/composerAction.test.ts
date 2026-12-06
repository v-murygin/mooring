import { describe, expect, it } from 'vitest'

import { primaryAction, type PrimaryAction } from './composerAction'

type Row = [hasText: boolean, offline: boolean, working: boolean, want: PrimaryAction]

describe('primaryAction', () => {
  it('follows the table', () => {
    const rows: Row[] = [
      // hasText offline working
      [true, false, false, 'send'],
      [true, false, true, 'send'], // typing a follow-up never interrupts
      [true, true, false, 'idle'], // the Mac is offline
      [true, true, true, 'idle'],
      [false, false, true, 'interrupt'],
      [false, true, true, 'idle'], // offline: nothing would arrive
      [false, false, false, 'idle'], // empty and idle: a disabled Send
    ]
    for (const [hasText, offline, working, want] of rows) {
      expect(primaryAction({ hasText, offline, working }), JSON.stringify({ hasText, offline, working })).toBe(want)
    }
  })
})
