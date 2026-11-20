import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { MemoryRouter } from 'react-router-dom'

import { PageHeader, PageShell } from './PageShell'

afterEach(cleanup)

describe('PageShell', () => {
  it('is one width, with no prop to change it', () => {
    // Board -> Task -> Run used to rewrap and re-centre twice in two clicks.
    const { container } = render(<PageShell>body</PageShell>)
    expect(container.firstElementChild?.className).toContain('max-w-3xl')
  })
})

describe('PageHeader', () => {
  it('emits the screen its one h1', () => {
    render(<MemoryRouter><PageHeader title="Run" /></MemoryRouter>)
    expect(screen.getByRole('heading', { level: 1, name: 'Run' })).toBeInTheDocument()
  })

  it('keeps the Board an h1 without printing the word twice', () => {
    // The nav already says "Board" 40px above, with aria-current.
    render(<MemoryRouter><PageHeader title="Board" titleHidden /></MemoryRouter>)
    expect(screen.getByRole('heading', { level: 1, name: 'Board' }).className)
      .toContain('sr-only')
  })

  it('carries the back link, the machine meta and the sibling nav', () => {
    render(
      <MemoryRouter>
        <PageHeader
          title="Run"
          back={{ to: '/t/7', label: '#7' }}
          meta={<span className="machine">r1</span>}
          nav={<a href="/t/7/evidence">Evidence - what each check measured</a>}
        />
      </MemoryRouter>,
    )
    expect(screen.getByRole('link', { name: '#7' })).toHaveAttribute('href', '/t/7')
    expect(screen.getByText('r1').className).toContain('machine')
    expect(screen.getByRole('link', { name: /Evidence/ })).toBeInTheDocument()
  })
})
