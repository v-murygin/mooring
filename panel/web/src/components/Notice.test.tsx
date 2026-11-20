import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { Notice } from './Notice'

afterEach(cleanup)

describe('Notice', () => {
  it('interrupts for a refusal', () => {
    render(<Notice>kind not in the registry</Notice>)
    expect(screen.getByRole('alert')).toHaveTextContent('kind not in the registry')
  })

  it('is polite for a confirmation', () => {
    // "hold asked for" is not a refusal and nothing is waiting on the reader.
    render(<Notice tone="idle">hold asked for</Notice>)
    expect(screen.getByRole('status')).toHaveAttribute('aria-live', 'polite')
  })

  it('renders core word for word, line breaks and all', () => {
    render(<Notice tone="warn">{'first line\nsecond line'}</Notice>)
    const said = screen.getByRole('alert')
    expect(said.textContent).toBe('first line\nsecond line')
    expect(said.className).toContain('whitespace-pre-wrap')
  })
})
