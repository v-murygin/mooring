import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'

import { Disclosure } from './Disclosure'

afterEach(cleanup)

const panelOf = (button: HTMLElement) =>
  document.getElementById(button.getAttribute('aria-controls') as string)

describe('Disclosure', () => {
  it('is a real button that says which way it is folded and what it folds', () => {
    render(<Disclosure title="History"><p>row one</p></Disclosure>)
    const button = screen.getByRole('button', { name: 'History' })
    expect(button.tagName).toBe('BUTTON')
    expect(button).toHaveAttribute('aria-expanded', 'false')
    expect(panelOf(button)).toContainElement(screen.getByText('row one'))
  })

  it('keeps a closed panel in the DOM and out of sight', () => {
    // THE PIN. Two screens fold sections whose children poll and whose contents
    // existing tests reach for by text; unmounting would stop the fetch and hide
    // the content from every one of those queries. Both halves of this assertion
    // are the contract - mounted, and not visible.
    render(<Disclosure title="History"><p>row one</p></Disclosure>)
    expect(screen.getByText('row one')).toBeInTheDocument()
    expect(screen.getByText('row one')).not.toBeVisible()
  })

  it('opens on a press and closes again', () => {
    render(<Disclosure title="History"><p>row one</p></Disclosure>)
    const button = screen.getByRole('button', { name: 'History' })
    fireEvent.click(button)
    expect(button).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('row one')).toBeVisible()
    fireEvent.click(button)
    expect(button).toHaveAttribute('aria-expanded', 'false')
    expect(screen.getByText('row one')).not.toBeVisible()
  })

  it('opens on mount where the caller has a reason to', () => {
    // "Needs input" opens for a session waiting on the owner and stays shut for
    // one that is not. A question must never be folded away.
    render(<Disclosure title="Needs input" defaultOpen><p>waiting on a permission prompt</p></Disclosure>)
    expect(screen.getByRole('button', { name: 'Needs input' })).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('waiting on a permission prompt')).toBeVisible()
  })

  it('opens when the caller\'s reason arrives on a later poll', () => {
    // THE PIN FOR THE LATCH. The session row repolls, and a session that was
    // running can be waiting on the owner at the next poll - so a "Needs input"
    // fold can mount shut and become one that must be open. Read once on mount,
    // it would stay shut for the life of the page.
    const { rerender } = render(
      <Disclosure title="Needs input" defaultOpen={false}><p>waiting on a permission prompt</p></Disclosure>,
    )
    expect(screen.getByText('waiting on a permission prompt')).not.toBeVisible()
    rerender(<Disclosure title="Needs input" defaultOpen><p>waiting on a permission prompt</p></Disclosure>)
    expect(screen.getByRole('button', { name: 'Needs input' })).toHaveAttribute('aria-expanded', 'true')
    expect(screen.getByText('waiting on a permission prompt')).toBeVisible()
  })

  it('leaves the fold alone in the other direction', () => {
    // The latch is one-way on purpose: a reader who opened this is not overruled
    // by the next poll.
    const { rerender } = render(
      <Disclosure title="Needs input" defaultOpen><p>waiting on a permission prompt</p></Disclosure>,
    )
    rerender(<Disclosure title="Needs input" defaultOpen={false}><p>waiting on a permission prompt</p></Disclosure>)
    expect(screen.getByText('waiting on a permission prompt')).toBeVisible()
  })

  it('does not re-open a fold the reader pressed shut', () => {
    // The prop's own rising edge moves the fold, not its steady value - or every
    // poll would undo the press.
    const { rerender } = render(
      <Disclosure title="Needs input" defaultOpen><p>waiting on a permission prompt</p></Disclosure>,
    )
    fireEvent.click(screen.getByRole('button', { name: 'Needs input' }))
    expect(screen.getByText('waiting on a permission prompt')).not.toBeVisible()
    rerender(<Disclosure title="Needs input" defaultOpen><p>waiting on a permission prompt</p></Disclosure>)
    expect(screen.getByText('waiting on a permission prompt')).not.toBeVisible()
  })

  it('says how much is inside it while it is shut', () => {
    render(<Disclosure title="History" summary="(24)"><p>row one</p></Disclosure>)
    expect(screen.getByRole('button', { name: 'History (24)' })).toBeInTheDocument()
  })

  it('keeps the chevron out of what a screen reader says', () => {
    // `aria-expanded` already says open or closed; a chevron announced beside it
    // says the same thing twice.
    const { container } = render(<Disclosure title="History"><p>row one</p></Disclosure>)
    expect(container.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
    expect(screen.getByRole('button', { name: 'History' })).toBeInTheDocument()
  })

  it('is drawn as a Section is drawn, one step folded', () => {
    const { container } = render(
      <Disclosure title="Metadata" tone="blocked"><p>repo</p></Disclosure>,
    )
    expect(screen.getByRole('heading', { level: 2, name: 'Metadata' })).toBeInTheDocument()
    expect(container.querySelector('.bg-surface')).not.toBeNull()
    expect(container.querySelector('.border-l-st-blocked')).not.toBeNull()
  })

  it('drops to h3 where it is composed inside another screen', () => {
    render(<Disclosure title="Accounts" as="h3">none</Disclosure>)
    expect(screen.getByRole('heading', { level: 3, name: 'Accounts' })).toBeInTheDocument()
  })

  it('owns no surface when it is unboxed', () => {
    const { container } = render(
      <Disclosure title="Needs you" boxed={false}><ul><li>a session</li></ul></Disclosure>,
    )
    expect(container.querySelector('.bg-surface')).toBeNull()
  })

  it('puts a control on the heading line outside the trigger', () => {
    // A button inside a button is not a thing the DOM has, so `action` is a
    // sibling of the trigger and pressing it must not fold anything.
    render(
      <Disclosure title="History" action={<button type="button">Show all</button>}>
        <p>row one</p>
      </Disclosure>,
    )
    const showAll = screen.getByRole('button', { name: 'Show all' })
    fireEvent.click(showAll)
    expect(screen.getByRole('button', { name: 'History' }))
      .toHaveAttribute('aria-expanded', 'false')
  })
})
