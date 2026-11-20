import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import { PageHeader, PageShell } from './PageShell'

afterEach(cleanup)

describe('PageShell', () => {
  it('is one width, with no prop to change it', () => {
    // Moving between screens never rewraps or re-centres the page.
    const { container } = render(<PageShell>body</PageShell>)
    expect(container.firstElementChild?.className).toContain('max-w-3xl')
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
})
