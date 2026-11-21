import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { Loading } from './Loading'

afterEach(cleanup)

describe('Loading', () => {
  it('announces itself, because there is no aria-live anywhere else', () => {
    render(<Loading />)
    const line = screen.getByRole('status')
    expect(line).toHaveAttribute('aria-live', 'polite')
    expect(line.textContent).toBe('Loading…')
  })

  it('names what is loading when the screen knows', () => {
    render(<Loading level="block" what="Waiting for the machines" />)
    expect(screen.getByRole('status').textContent).toBe('Waiting for the machines…')
  })

  it('draws still rows for a list whose shape is known, and still says the word', () => {
    const { container } = render(<Loading level="rows" count={4} what="Loading sessions" />)
    const status = screen.getByRole('status')
    expect(status).toHaveAttribute('aria-live', 'polite')
    expect(status.textContent).toBe('Loading sessions…')
    expect(screen.getByText('Loading sessions…').className).toContain('sr-only')
    const rows = container.querySelectorAll('[aria-hidden="true"]')
    expect(rows).toHaveLength(4)
    for (const row of rows) expect(row.className).not.toContain('animate-')
  })
})
