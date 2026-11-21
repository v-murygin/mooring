import { afterEach, describe, expect, it, vi } from 'vitest'
import { cleanup, fireEvent, render, screen } from '@testing-library/react'

import { Toggle } from './Toggle'

afterEach(cleanup)

describe('Toggle', () => {
  it('carries its state in aria-pressed and in a class that compiles', () => {
    // `data-[pressed]:` would compile to an attribute selector nothing here
    // sets, so every toggle would draw its pressed state identically to its
    // unpressed one. Silently.
    //
    // The fill asserted is `primary` and not `well`: ground -> well is 1.13:1
    // in light, at the just-noticeable difference, so the pressed state was
    // legible to a screen reader and to nobody looking at it.
    render(<Toggle pressed onToggle={() => {}}>active only ✓</Toggle>)
    const button = screen.getByRole('button', { name: /active only/i })
    expect(button).toHaveAttribute('aria-pressed', 'true')
    expect(button.className).toContain('aria-pressed:bg-primary')
    expect(button.className).toContain('aria-pressed:hover:bg-primary/90')
    expect(button.className).toContain('rounded-full')
  })

  it('keeps its identifying words when it is not pressed', () => {
    render(<Toggle pressed={false} onToggle={() => {}}>active only</Toggle>)
    expect(screen.getByRole('button', { name: /active only/i }))
      .toHaveAttribute('aria-pressed', 'false')
  })

  it('toggles', () => {
    const onToggle = vi.fn()
    render(<Toggle pressed={false} onToggle={onToggle} size="sm">external</Toggle>)
    fireEvent.click(screen.getByRole('button', { name: 'external' }))
    expect(onToggle).toHaveBeenCalledOnce()
  })
})
