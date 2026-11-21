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

  it('draws its tint over its own surface, so it reads the same on a sheet or the dock', () => {
    // A /15 tint straight on `--raised` in dark measures 4.32:1 for bad;
    // over `--surface` it is >= 4.85:1 (DESIGN.md 2.2).
    const { container } = render(<StateChip label="failed" tone="bad" data-state="failed" />)
    const shell = container.firstElementChild as HTMLElement
    expect(shell).toHaveAttribute('data-state', 'failed')
    expect(shell.className).toContain('bg-surface')
    expect(screen.getByText('failed').parentElement?.className).toContain('bg-st-bad/15')
  })
})
