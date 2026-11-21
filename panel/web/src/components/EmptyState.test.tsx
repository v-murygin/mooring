import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { Inbox } from 'lucide-react'

import { EmptyState } from './EmptyState'

afterEach(cleanup)

describe('EmptyState', () => {
  it('says what is empty and cannot be made to look like a failure', () => {
    // There is no tone prop on purpose: "nothing waiting on you" is the panel's
    // most dangerous screen if a refusal can produce the same drawing.
    const { container } = render(<EmptyState>Nothing waiting on you.</EmptyState>)
    expect(screen.getByText('Nothing waiting on you.')).toBeInTheDocument()
    const box = container.firstElementChild as HTMLElement
    expect(box.outerHTML).not.toContain('st-')
    // No box: neither a fill nor a border that could read as a card or a row.
    expect(box.className).not.toMatch(/(^|\s)(bg-|border)/)
  })

  it('leads with a hidden icon and ends with an action when given them', () => {
    const { container } = render(
      <EmptyState icon={Inbox} action={<button type="button">New session</button>}>
        No sessions yet.
      </EmptyState>,
    )
    expect(container.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
    expect(screen.getByRole('button', { name: 'New session' })).toBeInTheDocument()
  })
})
