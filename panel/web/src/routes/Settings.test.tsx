import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import { Settings } from './Settings'

afterEach(cleanup)

describe('Settings', () => {
  it('Settings links to Machines and Health and holds the theme', () => {
    render(<MemoryRouter><Settings /></MemoryRouter>)
    expect(screen.getByRole('heading', { level: 1, name: 'Settings' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Machines' })).toHaveAttribute('href', '/machines')
    expect(screen.getByRole('link', { name: 'Health' })).toHaveAttribute('href', '/health')
    expect(screen.getByRole('button', { name: 'Light' })).toHaveAttribute('aria-pressed')
    expect(screen.getByRole('button', { name: 'Dark' })).toHaveAttribute('aria-pressed')
    expect(screen.getByRole('button', { name: 'System' })).toHaveAttribute('aria-pressed')
  })
})
