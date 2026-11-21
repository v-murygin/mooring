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

  it('lets the tint REPLACE the fill and brings its own surface under it', () => {
    // A tint composited over the well fill drops tone text to 3.7-4.1:1 in
    // light, and straight onto `--raised` (a dialog, the dock) to 4.32:1 in
    // dark. Over `--surface` it is the measured pair, wherever the well lands.
    const { container } = render(<Well tone="warn">x</Well>)
    const well = container.firstElementChild as HTMLElement
    expect(well.className).toContain('bg-surface')
    expect(well.className).not.toContain('bg-well')
    const tint = well.querySelector('.bg-st-warn\\/15')
    expect(tint).toHaveAttribute('aria-hidden', 'true')
    expect(tint?.className).toContain('-z-10')
    expect(well.className).toContain('isolate')
  })
})
