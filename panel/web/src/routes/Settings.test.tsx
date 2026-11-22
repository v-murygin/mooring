import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import { Settings } from './Settings'

afterEach(cleanup)

describe('Settings', () => {
  it('Settings links to Machines, Schedules and Health and holds the theme', () => {
    render(<MemoryRouter><Settings /></MemoryRouter>)
    expect(screen.getByRole('heading', { level: 1, name: 'Settings' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Machines' })).toHaveAttribute('href', '/machines')
    expect(screen.getByRole('link', { name: 'Schedules' })).toHaveAttribute('href', '/schedules')
    expect(screen.getByRole('link', { name: 'Health' })).toHaveAttribute('href', '/health')
    // System lists them in the nav's order.
    const system = screen.getByRole('region', { name: 'System' })
    expect(within(system).getAllByRole('link').map((a) => a.textContent)).toEqual(['Machines', 'Schedules', 'Health'])
    expect(screen.getByRole('button', { name: 'Light' })).toHaveAttribute('aria-pressed')
    expect(screen.getByRole('button', { name: 'Dark' })).toHaveAttribute('aria-pressed')
    expect(screen.getByRole('button', { name: 'System' })).toHaveAttribute('aria-pressed')
  })

  it('the header names Tether Panel', () => {
    render(<MemoryRouter><Settings /></MemoryRouter>)
    expect(screen.getByText('Tether Panel', { selector: 'p' })).toBeInTheDocument()
  })
})
