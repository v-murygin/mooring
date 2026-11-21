import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'

import { Segmented } from './Segmented'

afterEach(cleanup)

const OPTIONS = [
  { value: 'active', label: 'Active' },
  { value: 'ended', label: 'Ended' },
  { value: 'all', label: 'All' },
]

describe('Segmented', () => {
  it('is a named group of buttons, each named by its label', () => {
    render(<Segmented label="Show" value="active" options={OPTIONS} onChange={() => {}} />)
    const group = screen.getByRole('group', { name: 'Show' })
    expect(group.querySelectorAll('button')).toHaveLength(3)
    for (const name of ['Active', 'Ended', 'All']) {
      expect(screen.getByRole('button', { name })).toBeInTheDocument()
    }
  })

  it('says which one is chosen in aria-pressed, and draws it', () => {
    render(<Segmented label="Show" value="ended" options={OPTIONS} onChange={() => {}} />)
    expect(screen.getByRole('button', { name: 'Ended' })).toHaveAttribute('aria-pressed', 'true')
    expect(screen.getByRole('button', { name: 'Active' })).toHaveAttribute('aria-pressed', 'false')
    expect(screen.getByRole('button', { name: 'Ended' }).className).toContain('aria-pressed:bg-surface')
  })

  it('hands the pressed value to onChange', () => {
    const onChange = vi.fn()
    render(<Segmented label="Show" value="active" options={OPTIONS} onChange={onChange} />)
    fireEvent.click(screen.getByRole('button', { name: 'All' }))
    expect(onChange).toHaveBeenCalledWith('all')
  })
})
