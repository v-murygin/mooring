import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { Banner } from './Banner'

afterEach(cleanup)

describe('Banner', () => {
  it('gives a stale reading real weight', () => {
    // A stale reading drawn with no weight is the opposite of the point: an
    // error must never be mistakable for an empty list.
    render(<Banner kind="stale" />)
    expect(screen.getByText('Showing older data').className).toContain('text-st-warn')
  })

  it('keeps the body in the text colour, with only the title and icon in the tone', () => {
    // A strip of tone-coloured prose reads as decoration; the title says the
    // state, the body says what it means.
    const { container } = render(<Banner kind="unreachable" />)
    expect(container.firstElementChild?.className).toContain('text-foreground')
    expect(screen.getByText('core is not answering').className).toContain('text-st-bad')
  })

  it('owns no outer margin', () => {
    // The screen's `space-y-*` owns the gap under it. With `mb-4` here the same
    // banner would sit at a different height on every screen, and a screen
    // would need a wrapper `<div>` only to stop the two spacings adding up.
    const { container } = render(<Banner kind="stale" />)
    expect(container.firstElementChild?.className).not.toMatch(/\bm[btxy]?-/)
  })

  it('renders the token name as a machine value', () => {
    render(<Banner kind="misconfigured" />)
    expect(screen.getByText('WM_PANEL_TOKEN').className).toContain('machine')
  })
})
