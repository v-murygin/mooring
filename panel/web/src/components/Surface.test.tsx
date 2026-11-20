import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render } from '@testing-library/react'

import { PanelCard, Well } from './Surface'

afterEach(cleanup)

describe('PanelCard', () => {
  it('carries state on its edge and never on its fill', () => {
    // Every session card in a list has a tone. A tint here would make a normal
    // list a page of filled colour blocks, and the rail would stop meaning anything.
    const { container } = render(<PanelCard tone="bad">x</PanelCard>)
    const card = container.firstElementChild as HTMLElement
    expect(card.className).toContain('border-l-st-bad')
    expect(card.className).toContain('bg-surface')
    expect(card.className).not.toContain('bg-st-bad')
  })

  it('renders as the element the caller needs', () => {
    const { container } = render(<PanelCard as="li">x</PanelCard>)
    expect(container.firstElementChild?.tagName).toBe('LI')
  })

  it('draws no left border at all when it is calm', () => {
    const { container } = render(<PanelCard>x</PanelCard>)
    expect(container.firstElementChild?.className).not.toContain('border-l-[3px]')
  })
})

describe('Well', () => {
  it('is filled when it has no tone', () => {
    const { container } = render(<Well>x</Well>)
    expect(container.firstElementChild?.className).toContain('bg-well')
  })

  it('lets the tint REPLACE the fill, not sit on it', () => {
    // A tint composited over the well fill drops tone text to 3.7-4.1:1 in
    // light; on the card underneath it measures 5.4-5.7:1.
    const { container } = render(<Well tone="warn">x</Well>)
    const well = container.firstElementChild as HTMLElement
    expect(well.className).toContain('bg-st-warn/15')
    expect(well.className).not.toContain('bg-well')
  })
})
