import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'

import App from './App'

afterEach(cleanup)

function open(path: string) {
  window.history.pushState({}, '', path)
  return render(<App />)
}

describe('the navigation', () => {
  it('has its five links', () => {
    open('/')
    expect(screen.getAllByRole('link').map((a) => [a.textContent, a.getAttribute('href')])).toEqual([
      ['Sessions', '/'],
      ['Machines', '/machines'],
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
    fireEvent.click(screen.getByRole('link', { name: 'Machines' }))
    await screen.findByRole('heading', { name: 'Machines' })
    expect(document.activeElement).toBe(main)
  })
})

describe('the routes', () => {
  it('/ renders the Sessions screen', async () => {
    open('/')
    expect(await screen.findByRole('heading', { level: 1, name: 'Sessions' })).toBeInTheDocument()
  })

  it.each([
    ['/new', 'New session', 'P5'],
    ['/machines', 'Machines', 'P5'],
    ['/health', 'Health', 'P5'],
    ['/settings', 'Settings', 'P5'],
  ])('%s renders its stub', async (path, title, task) => {
    open(path)
    expect(await screen.findByRole('heading', { level: 1, name: title })).toBeInTheDocument()
    expect(screen.getByText(`Arrives with task ${task}`)).toBeInTheDocument()
  })
})
