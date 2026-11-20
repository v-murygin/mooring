import { describe, expect, it } from 'vitest'

import { durationLabel, secondsLabel } from './age'

describe('durationLabel', () => {
  it('says minutes under an hour and hours with minutes above', () => {
    expect(durationLabel(0)).toBe('0m')
    expect(durationLabel(59)).toBe('59m')
    expect(durationLabel(90)).toBe('1h 30m')
  })
})

describe('secondsLabel', () => {
  it('rounds a fractional beat age to whole seconds', () => {
    // `/api/health` publishes the age as a float - 5.282686 used to print raw.
    expect(secondsLabel(5.282686)).toBe('5s')
    expect(secondsLabel(0.4)).toBe('0s')
  })

  it('switches to the minutes shape from a minute up', () => {
    expect(secondsLabel(59.4)).toBe('59s')
    expect(secondsLabel(60)).toBe('1m')
    expect(secondsLabel(3725)).toBe('1h 2m')
  })
})
