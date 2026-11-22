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
  it('hides every link icon from a screen reader', () => {
    // The mark moved to the sidebar's brand row; the nav holds only the link
    // icons, one per link. A nested <svg> would be counted too.
    const svgs = Array.from(nav().querySelectorAll('a svg'))
    expect(svgs.length).toBeGreaterThanOrEqual(5)
    for (const svg of svgs) {
      expect(svg.closest('[aria-hidden="true"]')).not.toBeNull()
    }
  })

  it('names each link by its label', () => {
    const labels = ['Sessions', 'Machines', 'Schedules', 'Health', 'Settings', 'New session']
    const primary = nav()
    // The accessible name, not just the text: on a phone New session's word
    // is sr-only beside its pen, and it still names the link.
    for (const name of labels) {
      expect(within(primary).getByRole('link', { name })).toBeInTheDocument()
    }
    expect(within(primary).getAllByRole('link').map((a) => a.textContent)).toEqual(labels)
  })

  it('puts New session last in the DOM, whatever CSS order draws it in', () => {
    const links = within(nav()).getAllByRole('link')
    expect(links.at(-1)).toHaveAttribute('href', '/new')
  })

  it('Schedules sits between Machines and Health, and a schedule marks it', () => {
    nav('/schedules/3')
    const link = screen.getByRole('link', { name: 'Schedules' })
    expect(link).toHaveAttribute('href', '/schedules')
    expect(link).toHaveAttribute('aria-current', 'page')
    // On a phone it is reached from Settings, as Health is.
    expect(link.closest('li')).toHaveClass('max-md:hidden')
  })

  it('marks the tile for the current screen', () => {
    nav('/health')
    expect(screen.getByRole('link', { name: 'Health' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('link', { name: 'Sessions' })).not.toHaveAttribute('aria-current')
  })
})
