import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'

import App from './App'

// Every lazy chunk fails to load, as an old tab's hashed files do after a deploy.
vi.mock('./routes/Schedules', () => {
  throw new Error('Failed to fetch dynamically imported module')
})
vi.mock('./routes/Shell', () => {
  throw new Error('Failed to fetch dynamically imported module')
})
vi.mock('./components/CommandPalette', () => {
  throw new Error('Failed to fetch dynamically imported module')
})

afterEach(() => {
  cleanup()
  vi.restoreAllMocks()
})

function open(path: string) {
  window.history.pushState({}, '', path)
  return render(<App />)
}

describe('a chunk that cannot load', () => {
  it('a lazy screen shows a notice and a Reload button, and the nav stays', async () => {
    // React reports each caught error on the console; the boundary is the point here.
    vi.spyOn(console, 'error').mockImplementation(() => {})
    open('/schedules')
    expect(await screen.findByText('Could not load this screen.')).toBeInTheDocument()
    expect(screen.getByRole('navigation', { name: 'Primary' })).toBeInTheDocument()
    expect(screen.queryByText(/^Loading/)).not.toBeInTheDocument()
    const reload = vi.fn()
    vi.spyOn(window, 'location', 'get').mockReturnValue({ ...window.location, reload })
    fireEvent.click(screen.getByRole('button', { name: 'Reload' }))
    expect(reload).toHaveBeenCalledOnce()
  })

  it('the shell screen, the only one with xterm, is a chunk of its own', async () => {
    // It resolves lazily or not at all: the mock above makes a static import of the screen
    // fail this whole file, so only the route's own dynamic import can reach it.
    vi.spyOn(console, 'error').mockImplementation(() => {})
    open('/machines/3/shell')
    expect(await screen.findByText('Could not load this screen.')).toBeInTheDocument()
    expect(screen.getByRole('navigation', { name: 'Primary' })).toBeInTheDocument()
  })

  it('a palette that cannot load leaves the screen in place', async () => {
    vi.spyOn(console, 'error').mockImplementation(() => {})
    open('/')
    fireEvent.keyDown(document, { key: 'k', metaKey: true })
    expect(await screen.findByRole('heading', { level: 1, name: 'Sessions' })).toBeInTheDocument()
    // Give the rejected import its turn; the screen is still there after it.
    await new Promise((r) => setTimeout(r, 20))
    expect(screen.getByRole('heading', { level: 1, name: 'Sessions' })).toBeInTheDocument()
    expect(screen.getByRole('navigation', { name: 'Primary' })).toBeInTheDocument()
    expect(screen.queryByRole('dialog')).not.toBeInTheDocument()
  })
})
