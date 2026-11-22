import { describe, expect, it } from 'vitest'

import { activeToken, applyChoice, finalizeMessage, loneCommand, savesDefaultModel } from '@/lib/mentions'

describe('activeToken', () => {
  it('a slash only counts at position 0', () => {
    expect(activeToken('/rev', 4)).toEqual({ kind: '/', start: 0, end: 4, query: 'rev' })
    expect(activeToken('/', 1)).toEqual({ kind: '/', start: 0, end: 1, query: '' })
    expect(activeToken('/code-review:code-review', 3)).toEqual({ kind: '/', start: 0, end: 24, query: 'co' })
    expect(activeToken('look /rev', 9)).toBeNull()
    expect(activeToken(' /rev', 5)).toBeNull()
    // The caret past the command (its arguments) is no longer in the token.
    expect(activeToken('/review 12', 10)).toBeNull()
    expect(activeToken('/review', 0)).toBeNull()
  })

  it('an @ needs start or whitespace before it', () => {
    expect(activeToken('@src', 4)).toEqual({ kind: '@', start: 0, end: 4, query: 'src' })
    expect(activeToken('see @src/A', 10)).toEqual({ kind: '@', start: 4, end: 10, query: 'src/A' })
    expect(activeToken('line\n@a', 7)).toEqual({ kind: '@', start: 5, end: 7, query: 'a' })
    expect(activeToken('mail me@example.com', 19)).toBeNull()
    expect(activeToken('x@', 2)).toBeNull()
    // The caret before the @ is outside the token; mid-token, the query stops at the caret.
    expect(activeToken('@src', 0)).toBeNull()
    expect(activeToken('@src/App.tsx now', 4)).toEqual({ kind: '@', start: 0, end: 12, query: 'src' })
    expect(activeToken('@src ', 5)).toBeNull()
  })
})

describe('applyChoice', () => {
  it('a command ends in one space', () => {
    expect(applyChoice('/rev', activeToken('/rev', 4)!, 'review', false)).toEqual({ text: '/review ', caret: 8 })
    // A space already after the token is reused, not doubled.
    expect(applyChoice('/re 12', activeToken('/re 12', 3)!, 'review', false)).toEqual({ text: '/review 12', caret: 8 })
  })

  it('a file ends in a space; a folder in a slash with the caret after it', () => {
    const text = 'look at @sr please'
    const token = activeToken(text, 11)!
    expect(applyChoice(text, token, 'src/App.tsx', false)).toEqual({ text: 'look at @src/App.tsx please', caret: 21 })
    expect(applyChoice(text, token, 'src', true)).toEqual({ text: 'look at @src/ please', caret: 13 })
    expect(applyChoice('@s', activeToken('@s', 2)!, 'src/', true)).toEqual({ text: '@src/', caret: 5 })
    // The rest of the token past the caret is replaced too.
    expect(applyChoice('@srcXYZ', activeToken('@srcXYZ', 2)!, 'src/a.ts', false)).toEqual({ text: '@src/a.ts ', caret: 10 })
  })
})

describe('finalizeMessage', () => {
  it('never ends a message inside an @ token', () => {
    for (const text of ['@a', 'look at @src/App.tsx', 'two\n@b', '@']) {
      const out = finalizeMessage(text)
      expect(out).toBe(`${text} `)
      expect(activeToken(out, out.length)).toBeNull()
    }
    for (const text of ['mail me@example.com', '@a then', '/review', 'plain']) {
      expect(finalizeMessage(text)).toBe(text)
    }
  })
})

describe('loneCommand', () => {
  it('is the name of a message that is one /word and nothing else', () => {
    expect(loneCommand('/hel')).toBe('hel')
    expect(loneCommand('/help ')).toBe('help')
    expect(loneCommand('/code-review:code-review\n')).toBe('code-review:code-review')
    expect(loneCommand('/')).toBe('')
  })

  it('is null for words after it, a path, a leading space or plain text', () => {
    for (const text of ['/review the diff', '/Users/me/a.png', ' /hel', 'hel', '@a.md', '']) {
      expect(loneCommand(text)).toBeNull()
    }
  })

  it('is null for a lone token with a dot: a command name never has one', () => {
    for (const text of ['/notes.md', '/v1.2', '/.env', '/a.b ']) {
      expect(loneCommand(text)).toBeNull()
    }
  })
})

describe('savesDefaultModel', () => {
  it('is /model or /effort by name, any case, words or not, after trimming', () => {
    for (const text of ['/model haiku', '/model', '/effort high', ' /MODEL x', '/Effort\n']) {
      expect(savesDefaultModel(text)).toBe(true)
    }
    for (const text of ['/models', '/modelx y', 'use /model haiku', '/review', 'model', '']) {
      expect(savesDefaultModel(text)).toBe(false)
    }
  })
})
