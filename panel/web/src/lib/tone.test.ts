import { describe, expect, it } from 'vitest'

import { stateTone, statusTone, toneRail, toneTint } from './tone'

describe('the status scale', () => {
  it('gives the same tone to an obligation and a dispatch in the same state', () => {
    // Run.tsx and Evidence.tsx read these two vocabularies and used to disagree
    // about `overridden` - amber on one screen, sky on the other, for one row.
    expect(stateTone('open')).toBe('running')
    expect(stateTone('overridden')).toBe('blocked')
    expect(stateTone('superseded')).toBe('idle')
    expect(stateTone('passed')).toBe('good')
    expect(stateTone('reported')).toBe('good')
  })

  it('falls to the neutral tone for a state it has never heard of', () => {
    // The callers render the state's own name beside the tone, so a new state
    // reads even here.
    expect(stateTone('invented-last-week')).toBe('idle')
    expect(stateTone(null)).toBe('idle')
    expect(stateTone(undefined)).toBe('idle')
  })

  it('maps the eight task statuses', () => {
    expect(statusTone('in_progress')).toBe('running')
    expect(statusTone('paused_quota')).toBe('warn')
    expect(statusTone('done')).toBe('good')
    expect(statusTone('failed')).toBe('bad')
    for (const calm of ['queued', 'prepared', 'skipped', 'whatever']) {
      expect(statusTone(calm)).toBe('idle')
    }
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
