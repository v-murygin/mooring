import { describe, expect, it } from 'vitest'

import { ApiError } from '@/api/client'
import { cn, errorText, folderLeaf } from './utils'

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

describe('folderLeaf', () => {
  it("is the path's last part, a trailing slash or not, and the path itself when it has none", () => {
    expect(folderLeaf('/Users/me/app')).toBe('app')
    expect(folderLeaf('/Users/me/app/')).toBe('app')
    expect(folderLeaf('~/Development')).toBe('Development')
    expect(folderLeaf('app')).toBe('app')
    expect(folderLeaf('/')).toBe('/')
  })
})

describe('errorText', () => {
  it("says the error's own words, else the fallback", () => {
    expect(errorText(new ApiError('error', 409, 'A running session cannot be archived'), 'x'))
      .toBe('A running session cannot be archived')
    expect(errorText(new Error(''), 'core did not answer')).toBe('core did not answer')
    expect(errorText('boom', 'core did not answer')).toBe('core did not answer')
  })
})
