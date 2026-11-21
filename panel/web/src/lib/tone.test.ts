import { describe, expect, it } from 'vitest'

import { statusTone, toneRail, toneTint } from './tone'

describe('the status scale', () => {
  it('maps each session state to one tone', () => {
    // One function, so two screens that show one word never paint it differently.
    expect(statusTone('starting')).toBe('running')
    expect(statusTone('running')).toBe('running')
    expect(statusTone('needs_input')).toBe('blocked')
    expect(statusTone('idle')).toBe('idle')
    expect(statusTone('ended')).toBe('idle')
    expect(statusTone('unknown - machine offline')).toBe('warn')
  })

  it('maps a report or command outcome', () => {
    expect(statusTone('done')).toBe('good')
    expect(statusTone('failed')).toBe('bad')
  })

  it('falls to the neutral tone for a state it has never heard of', () => {
    // The callers render the state's own name beside the tone, so a new state
    // reads even here.
    expect(statusTone('invented-last-week')).toBe('idle')
    expect(statusTone(null)).toBe('idle')
    expect(statusTone(undefined)).toBe('idle')
  })

  it('draws nothing at all for idle', () => {
    // A rail on every row is a rail on nothing: idle gets no left border and no
    // tint, so a calm page is genuinely bare.
    expect(toneRail.idle).toBe('border-l-0')
    expect(toneTint.idle).toBe('')
  })

  it('keeps every tint on an alpha Tailwind actually emits', () => {
    // `/12` is not on the 0-100-by-five scale: it compiles to no rule at all and
    // the tint silently vanishes.
    for (const tint of Object.values(toneTint)) {
      if (tint === '') continue
      const alpha = Number(tint.split('/')[1])
      expect(alpha % 5).toBe(0)
    }
  })
})
