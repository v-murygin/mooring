import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { StatusChip } from './StatusChip'

afterEach(cleanup)

const chipOf = (word: string) => screen.getByText(word).parentElement as HTMLElement
const shellOf = (word: string) => chipOf(word).closest('[data-state]') as HTMLElement

describe('StatusChip', () => {
  it('prints the word, keeps the raw value, and paints the tone', () => {
    render(<StatusChip status="needs_input" />)
    expect(shellOf('needs input')).toHaveAttribute('data-state', 'needs_input')
    // No pill fill: the tone is on the word itself.
    expect(chipOf('needs input').className).toContain('text-st-blocked')
    expect(chipOf('needs input').className).not.toMatch(/(^|\s)bg-/)
  })

  it('gives each session state its own word and tone', () => {
    const cases: Array<[string, string, string]> = [
      ['starting', 'starting', 'st-running'],
      ['running', 'running', 'st-running'],
      ['needs_input', 'needs input', 'st-blocked'],
      ['idle', 'idle', 'st-idle'],
      ['ended', 'ended', 'st-idle'],
      ['unknown - machine offline', 'machine offline', 'st-warn'],
      ['done', 'done', 'st-good'],
      ['failed', 'failed', 'st-bad'],
    ]
    for (const [status, word, tone] of cases) {
      const { unmount } = render(<StatusChip status={status} />)
      expect(shellOf(word)).toHaveAttribute('data-state', status)
      expect(chipOf(word).className).toContain(tone)
      unmount()
    }
  })

  it('draws no emoji: the lamp or icon beside the word is hidden decoration', () => {
    for (const status of ['running', 'needs_input', 'unknown - machine offline', 'failed']) {
      const { container, unmount } = render(<StatusChip status={status} />)
      expect(container.textContent).not.toMatch(/\p{Extended_Pictographic}/u)
      const mark = (container.firstElementChild as HTMLElement).firstElementChild?.firstElementChild
      expect(mark).toHaveAttribute('aria-hidden', 'true')
      unmount()
    }
  })

  it('renders a status it has never heard of, with its own name', () => {
    render(<StatusChip status="invented" />)
    expect(chipOf('invented').className).toContain('st-idle')
  })

  it('pings when a session arrives at needs input, not when it was already there', () => {
    const { container, rerender } = render(<StatusChip status="needs_input" />)
    expect(container.querySelector('.animate-lamp-ping')).toBeNull()
    rerender(<StatusChip status="running" />)
    rerender(<StatusChip status="needs_input" />)
    expect(container.querySelector('.animate-lamp-ping')).not.toBeNull()
  })
})
