import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { StateChip } from './StateChip'

afterEach(cleanup)

describe('StateChip', () => {
  it('carries the meaning in the label and hides the glyph', () => {
    // bad and warn are 2.2 dE2000 apart under deuteranopia in light - the same
    // colour - so the word is not decoration, it is the signal.
    render(<StateChip label="failed" tone="bad" glyph="❌" />)
    const glyph = screen.getByText('❌')
    expect(glyph).toHaveAttribute('aria-hidden', 'true')
    expect(screen.getByText('failed')).toBeInTheDocument()
  })

  it('takes its colour from the one scale', () => {
    render(<StateChip label="done" tone="good" />)
    expect(screen.getByText('done').parentElement?.className).toContain('st-good')
  })
})
