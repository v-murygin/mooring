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
})
