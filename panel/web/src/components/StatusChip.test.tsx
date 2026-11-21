import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { StatusChip } from './StatusChip'

afterEach(cleanup)

describe('StatusChip', () => {
  it('draws the colour beside the glyph, so the glyph never carries the state alone', () => {
    // Without the colour, a state word rests on an emoji a reader can be blind
    // to, or see rendered as a box.
    render(<StatusChip status="needs_input" />)
    expect(screen.getByText('✋')).toHaveAttribute('aria-hidden', 'true')
    expect(screen.getByText('needs_input').parentElement?.className).toContain('st-blocked')
  })

  it('gives each session state its own glyph and tone', () => {
    const cases: Array<[string, string, string]> = [
      ['starting', '⏳', 'st-running'],
      ['running', '⚙️', 'st-running'],
      ['needs_input', '✋', 'st-blocked'],
      ['idle', '💤', 'st-idle'],
      ['ended', '⏹️', 'st-idle'],
      ['unknown - machine offline', '📴', 'st-warn'],
      ['done', '✅', 'st-good'],
      ['failed', '❌', 'st-bad'],
    ]
    for (const [status, glyph, tone] of cases) {
      const { unmount } = render(<StatusChip status={status} />)
      expect(screen.getByText(glyph)).toHaveAttribute('aria-hidden', 'true')
      expect(screen.getByText(status).parentElement?.className).toContain(tone)
      unmount()
    }
  })

  it('renders a status it has never heard of, with its own name', () => {
    render(<StatusChip status="invented" />)
    expect(screen.getByText('❔')).toBeInTheDocument()
    expect(screen.getByText('invented').parentElement?.className).toContain('st-idle')
  })
})
