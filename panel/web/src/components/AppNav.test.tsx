import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen, within } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import { AppNav } from './AppNav'

afterEach(cleanup)

function nav(path = '/') {
  render(<MemoryRouter initialEntries={[path]}><AppNav detail={false} /></MemoryRouter>)
  return screen.getByRole('navigation', { name: 'Primary' })
}

describe('AppNav', () => {
  it('hides every icon, the mark included, from a screen reader', () => {
    const svgs = nav().querySelectorAll('svg')
    // Five link icons plus the mark; a nested <svg> would be counted too.
    expect(svgs.length).toBeGreaterThanOrEqual(6)
    for (const svg of svgs) {
      expect(svg.closest('[aria-hidden="true"]')).not.toBeNull()
    }
  })

  it('names each link by its label', () => {
    const labels = ['Sessions', 'Machines', 'Health', 'Settings', 'New session']
    const primary = nav()
    // The accessible name, not just the text: New session's word is sr-only
    // beside its Plus, and it still names the link.
    for (const name of labels) {
      expect(within(primary).getByRole('link', { name })).toBeInTheDocument()
    }
    expect(within(primary).getAllByRole('link').map((a) => a.textContent)).toEqual(labels)
  })

  it('puts New session last in the DOM, whatever CSS order draws it in', () => {
    const links = within(nav()).getAllByRole('link')
    expect(links.at(-1)).toHaveAttribute('href', '/new')
  })

  it('marks the tile for the current screen', () => {
    nav('/health')
    expect(screen.getByRole('link', { name: 'Health' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('link', { name: 'Sessions' })).not.toHaveAttribute('aria-current')
  })
})
