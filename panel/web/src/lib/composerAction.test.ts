import { describe, expect, it } from 'vitest'

import { primaryAction, type PrimaryAction } from './composerAction'

type Row = [hasText: boolean, writer: boolean, dialog: boolean, offline: boolean, working: boolean, want: PrimaryAction]

describe('primaryAction', () => {
  it('follows the table', () => {
    const rows: Row[] = [
      // hasText writer dialog offline working
      [true, true, false, false, false, 'send'],
      [true, true, false, false, true, 'send'], // typing a follow-up never interrupts
      [true, true, true, false, false, 'idle'], // the dialog guard holds sends
      [true, true, false, true, false, 'idle'], // the Mac is offline
      [true, false, false, false, false, 'idle'], // not the writer
      [false, true, false, false, true, 'interrupt'],
      [false, true, true, false, true, 'interrupt'], // a dialog does not block Stop
      [false, true, false, true, true, 'idle'], // offline: nothing would arrive
      [false, false, false, false, true, 'idle'], // a reader cannot interrupt
      [false, true, false, false, false, 'idle'], // empty and idle: a disabled Send
      [true, true, true, false, true, 'idle'], // text in a dialog, working: neither
    ]
    for (const [hasText, writer, dialog, offline, working, want] of rows) {
      expect(primaryAction({ hasText, writer, dialog, offline, working }), JSON.stringify({ hasText, writer, dialog, offline, working })).toBe(want)
    }
  })
})
