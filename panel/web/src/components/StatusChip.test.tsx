import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { StatusChip } from './StatusChip'

afterEach(cleanup)

describe('StatusChip', () => {
  it('keeps the telegram.py glyph and adds the colour the glyph was carrying alone', () => {
    // done and failed used to be typographically identical: one grey, and the
    // whole state signal offloaded onto an emoji.
    render(<StatusChip status="failed" />)
    expect(screen.getByText('❌')).toHaveAttribute('aria-hidden', 'true')
    expect(screen.getByText('failed').parentElement?.className).toContain('st-bad')
  })

  it('renders a status it has never heard of, with its own name', () => {
    render(<StatusChip status="invented" />)
    expect(screen.getByText('❔')).toBeInTheDocument()
    expect(screen.getByText('invented').parentElement?.className).toContain('st-idle')
  })
})
