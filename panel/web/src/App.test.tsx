import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen, within } from '@testing-library/react'

import App from './App'

afterEach(cleanup)

function open(path: string) {
  window.history.pushState({}, '', path)
  return render(<App />)
}

describe('the navigation', () => {
  it('six links in order Sessions, Machines, Schedules, Health, Settings, New session', () => {
    open('/')
    // Inside the nav: the skip link is a seventh link, outside it.
    const nav = screen.getByRole('navigation', { name: 'Primary' })
    expect(within(nav).getAllByRole('link').map((a) => [a.textContent, a.getAttribute('href')])).toEqual([
      ['Sessions', '/'],
      ['Machines', '/machines'],
      ['Schedules', '/schedules'],
      ['Health', '/health'],
      ['Settings', '/settings'],
      ['New session', '/new'],
    ])
  })

  it('marks the screen you are on, and only that one', () => {
    open('/settings')
    expect(screen.getByRole('link', { name: 'Settings' })).toHaveAttribute('aria-current', 'page')
    expect(screen.getByRole('link', { name: 'Sessions' })).not.toHaveAttribute('aria-current')
  })

  it('moves focus into the new screen when a route swaps, and not before', async () => {
    open('/settings')
    const main = screen.getByRole('main')
    expect(document.activeElement).not.toBe(main)
    // The nav's link: Settings itself also links to Machines.
    const nav = screen.getByRole('navigation', { name: 'Primary' })
    fireEvent.click(within(nav).getByRole('link', { name: 'Machines' }))
    await screen.findByRole('heading', { name: 'Machines' })
    expect(document.activeElement).toBe(main)
  })

  it('the skip link targets main', () => {
    open('/settings')
    // First in the document, so Tab from a page load reaches it before the nav.
    const skip = screen.getAllByRole('link')[0]
    expect(skip).toHaveTextContent('Skip to content')
    expect(skip).toHaveAttribute('href', '#main')
    expect(document.getElementById('main')).toBe(screen.getByRole('main'))
  })

  it('the tab bar is marked hidden on a session route', () => {
    // CSS does not run in jsdom, so this reads the attribute the CSS keys on.
    open('/sessions/412')
    expect(screen.getByRole('navigation', { name: 'Primary' })).toHaveAttribute('data-detail', 'true')
    cleanup()
    open('/new')
    expect(screen.getByRole('navigation', { name: 'Primary' })).toHaveAttribute('data-detail', 'true')
    cleanup()
    open('/machines')
    expect(screen.getByRole('navigation', { name: 'Primary' })).toHaveAttribute('data-detail', 'false')
    cleanup()
    // A machine's detail is the same path with a query, and is a detail too.
    open('/machines?machine=1')
    expect(screen.getByRole('navigation', { name: 'Primary' })).toHaveAttribute('data-detail', 'true')
    cleanup()
    // The schedule form and a schedule own the bottom edge (Save); the list does not.
    open('/schedules/new')
    expect(screen.getByRole('navigation', { name: 'Primary' })).toHaveAttribute('data-detail', 'true')
    cleanup()
    open('/schedules/1')
    expect(screen.getByRole('navigation', { name: 'Primary' })).toHaveAttribute('data-detail', 'true')
    cleanup()
    open('/schedules')
    expect(screen.getByRole('navigation', { name: 'Primary' })).toHaveAttribute('data-detail', 'false')
  })
})

describe('the routes', () => {
  it('/ renders the Sessions screen', async () => {
    open('/')
    expect(await screen.findByRole('heading', { level: 1, name: 'Sessions' })).toBeInTheDocument()
  })

  it('/schedules renders the Schedules screen', async () => {
    open('/schedules')
    expect(await screen.findByRole('heading', { level: 1, name: 'Schedules' })).toBeInTheDocument()
  })

  it('Cmd+K opens the palette from its own chunk', async () => {
    // cmdk measures its list with these, and jsdom has neither.
    globalThis.ResizeObserver ??= class { observe() {} unobserve() {} disconnect() {} } as unknown as typeof ResizeObserver
    Element.prototype.scrollIntoView ??= () => {}
    open('/')
    fireEvent.keyDown(document, { key: 'k', metaKey: true })
    expect(await screen.findByRole('dialog', { name: 'Command palette' })).toBeInTheDocument()
  })

})
