import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { EmptyState } from './EmptyState'

afterEach(cleanup)

describe('EmptyState', () => {
  it('says what is empty and cannot be made to look like a failure', () => {
    // There is no tone prop on purpose: "nothing waiting on you" is the panel's
    // most dangerous screen if a refusal can produce the same drawing.
    render(<EmptyState>Nothing waiting on you.</EmptyState>)
    const box = screen.getByText('Nothing waiting on you.')
    expect(box.className).not.toContain('st-')
    expect(box.className).toContain('border-border')
  })
})
