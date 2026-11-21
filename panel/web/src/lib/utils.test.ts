import { describe, expect, it } from 'vitest'

import { cn } from './utils'

describe('cn', () => {
  it('keeps a panel font size beside a text colour', () => {
    // Plain twMerge read `text-body` as a colour and returned `text-meta` alone,
    // so a small default Button lost its ink text.
    expect(cn('text-body text-primary-foreground text-meta')).toBe('text-primary-foreground text-meta')
  })

  it('keeps a status colour beside a panel font size', () => {
    // Plain twMerge returned `text-st-blocked` alone: every chip lost its size.
    expect(cn('text-caption text-st-blocked')).toBe('text-caption text-st-blocked')
  })
})
