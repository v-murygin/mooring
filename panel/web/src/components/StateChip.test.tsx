import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'
import { WifiOff } from 'lucide-react'

import { StateChip } from './StateChip'

afterEach(cleanup)

describe('StateChip', () => {
  it('carries the meaning in the label and hides the icon', () => {
    // bad and warn are 2.2 dE2000 apart under deuteranopia in light - the same
    // colour - so the word is not decoration, it is the signal.
    const { container } = render(<StateChip label="offline" tone="warn" icon={WifiOff} />)
    expect(container.querySelector('svg')).toHaveAttribute('aria-hidden', 'true')
    expect(screen.getByText('offline')).toBeInTheDocument()
  })

  it('leads with a lamp when it has no icon', () => {
    const { container } = render(<StateChip label="active" tone="idle" />)
    expect(container.querySelector('[data-lamp="idle"]')).toHaveAttribute('aria-hidden', 'true')
    expect(container.querySelector('svg')).toBeNull()
  })

  it('takes its colour from the one scale', () => {
    render(<StateChip label="done" tone="good" />)
    expect(screen.getByText('done').parentElement?.className).toContain('st-good')
  })

  it('draws no pill: the tone is on the word, with no fill behind it', () => {
    const { container } = render(<StateChip label="failed" tone="bad" data-state="failed" />)
    const shell = container.firstElementChild as HTMLElement
    expect(shell).toHaveAttribute('data-state', 'failed')
    const word = screen.getByText('failed').parentElement as HTMLElement
    expect(word.className).toContain('text-st-bad')
    expect(container.innerHTML).not.toMatch(/\bbg-(surface|well|st-bad\/)/)
    expect(container.innerHTML).not.toContain('rounded-full px-')
  })
})
