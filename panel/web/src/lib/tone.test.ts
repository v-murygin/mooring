import { describe, expect, it } from 'vitest'

import { statusLabel, statusTone, toneDot, toneFill, toneRail, toneTint } from './tone'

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

  it('fills a block in the tone', () => {
    expect(toneFill.warn).toBe('bg-st-warn')
    expect(toneFill.bad).toBe('bg-st-bad')
  })

  it('lights the lamp in the dot colours, which exist for three tones only', () => {
    // A dot needs 3:1, not 4.5:1, so running, blocked and good take brighter
    // dot colours in light; idle, bad and warn reuse their own.
    expect(toneDot.blocked).toBe('bg-st-blocked-dot')
    expect(toneDot.running).toBe('bg-st-running-dot')
    expect(toneDot.good).toBe('bg-st-good-dot')
    expect(toneDot.idle).toBe('bg-st-idle')
    expect(toneDot.bad).toBe('bg-st-bad')
    expect(toneDot.warn).toBe('bg-st-warn')
  })

  it('prints a state as a word, shortening only the two raw values', () => {
    expect(statusLabel('needs_input')).toBe('needs input')
    expect(statusLabel('unknown - machine offline')).toBe('machine offline')
    expect(statusLabel('running')).toBe('running')
    expect(statusLabel('ended')).toBe('ended')
    // A word nobody has heard of still reads, verbatim.
    expect(statusLabel('invented-last-week')).toBe('invented-last-week')
  })
})
