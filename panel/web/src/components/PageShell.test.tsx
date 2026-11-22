import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import { AppBar, PageHeader, PageShell } from './PageShell'

afterEach(cleanup)

describe('PageShell', () => {
  it('runs narrow by default and wide for a grid', () => {
    // Two widths by shape, not by route: read narrow (Happy's 800px column),
    // scan across wide; both centred in the main panel.
    const { container, rerender } = render(<PageShell>body</PageShell>)
    expect(container.firstElementChild?.className).toContain('max-w-[800px]')
    expect(container.firstElementChild?.className).toContain('mx-auto')
    rerender(<PageShell width="wide">body</PageShell>)
    expect(container.firstElementChild?.className).toContain('max-w-6xl')
    expect(container.firstElementChild?.className).not.toContain('max-w-[800px]')
  })
})

describe('PageHeader', () => {
  it('emits the screen its one h1', () => {
    render(<MemoryRouter><PageHeader title="Session" /></MemoryRouter>)
    expect(screen.getByRole('heading', { level: 1, name: 'Session' })).toBeInTheDocument()
  })

  it('keeps the Sessions h1 without printing the word twice', () => {
    // The nav already says "Sessions" 40px above, with aria-current.
    render(<MemoryRouter><PageHeader title="Sessions" titleHidden /></MemoryRouter>)
    expect(screen.getByRole('heading', { level: 1, name: 'Sessions' }).className)
      .toContain('sr-only')
  })

  it('carries the back link, the machine meta and the sibling nav', () => {
    render(
      <MemoryRouter>
        <PageHeader
          title="Session"
          back={{ to: '/', label: 'All sessions' }}
          meta={<span className="machine">mac-studio</span>}
          nav={<a href="/sessions/7?tab=chat">Chat - the transcript</a>}
        />
      </MemoryRouter>,
    )
    expect(screen.getByRole('link', { name: 'All sessions' })).toHaveAttribute('href', '/')
    expect(screen.getByText('mac-studio').className).toContain('machine')
    expect(screen.getByRole('link', { name: /Chat/ })).toBeInTheDocument()
  })

  it('can keep its back link to a phone', () => {
    // From 768 the sidebar is the way back; the link stays in the DOM.
    render(<MemoryRouter><PageHeader title="Health" back={{ to: '/settings', label: 'Settings' }} backPhoneOnly /></MemoryRouter>)
    expect(screen.getByRole('link', { name: 'Settings' })).toHaveClass('md:hidden')
  })

  it('puts its actions beside the title', () => {
    render(<MemoryRouter><PageHeader title="Machines" actions={<button type="button">Add machine</button>} /></MemoryRouter>)
    expect(screen.getByRole('banner')).toContainElement(screen.getByRole('button', { name: 'Add machine' }))
  })
})

describe('AppBar', () => {
  it('is the screen h1, with a back link named for where it goes', () => {
    render(
      <MemoryRouter>
        <AppBar
          title="Panel redesign notes"
          back={{ to: '/', label: 'Sessions' }}
          subtitle={<span>mac-studio</span>}
          actions={<button type="button">Stop</button>}
        />
      </MemoryRouter>,
    )
    expect(screen.getByRole('heading', { level: 1, name: 'Panel redesign notes' })).toBeInTheDocument()
    expect(screen.getByRole('link', { name: 'Sessions' })).toHaveAttribute('href', '/')
    expect(screen.getByText('mac-studio')).toBeInTheDocument()
    expect(screen.getByRole('button', { name: 'Stop' })).toBeInTheDocument()
  })
})
