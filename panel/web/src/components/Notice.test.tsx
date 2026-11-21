import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { Notice } from './Notice'

afterEach(cleanup)

describe('Notice', () => {
  it('interrupts for a refusal', () => {
    render(<Notice>machine is offline</Notice>)
    expect(screen.getByRole('alert')).toHaveTextContent('machine is offline')
  })

  it('is polite for a confirmation', () => {
    // "stop asked for" is not a refusal and nothing is waiting on the reader.
    render(<Notice tone="idle">stop asked for</Notice>)
    expect(screen.getByRole('status')).toHaveAttribute('aria-live', 'polite')
  })

  it('leads with an icon that is not part of what is announced', () => {
    // bad and warn differ by shape as well as by word: a CircleX against a
    // TriangleAlert. The live element holds core's text and nothing else.
    const { container } = render(<Notice tone="warn">stale reading</Notice>)
    expect(container.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
    expect(screen.getByRole('alert').textContent).toBe('stale reading')
  })

  it('renders core word for word, line breaks and all', () => {
    render(<Notice tone="warn">{'first line\nsecond line'}</Notice>)
    const said = screen.getByRole('alert')
    expect(said.textContent).toBe('first line\nsecond line')
    expect(said.className).toContain('whitespace-pre-wrap')
  })
})
