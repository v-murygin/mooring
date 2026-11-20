import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { Banner } from './Banner'

afterEach(cleanup)

describe('Banner', () => {
  it('gives a stale reading real weight', () => {
    // It used to render with none at all, which is the opposite of the point:
    // an error must never be mistakable for an empty column.
    const { container } = render(<Banner kind="stale" />)
    expect(screen.getByText('Showing older data')).toBeInTheDocument()
    expect(container.firstElementChild?.className).toContain('st-warn')
  })

  it('keeps the body readable on its own tint', () => {
    // text-foreground and not the tone colour: that is what holds it above 12:1.
    const { container } = render(<Banner kind="unreachable" />)
    expect(container.firstElementChild?.className).toContain('text-foreground')
  })

  it('owns no outer margin', () => {
    // The screen's `space-y-*` owns the gap under it. With `mb-4` here the same
    // banner sat at four different heights across the panel, and Health had a
    // wrapper `<div>` written only to stop the two spacings adding up.
    const { container } = render(<Banner kind="stale" />)
    expect(container.firstElementChild?.className).not.toMatch(/\bm[btxy]?-/)
  })

  it('renders the token name as a machine value', () => {
    render(<Banner kind="misconfigured" />)
    expect(screen.getByText('WM_PANEL_TOKEN').className).toContain('machine')
  })
})
