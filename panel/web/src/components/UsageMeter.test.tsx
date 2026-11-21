import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { UsageMeter } from './UsageMeter'

afterEach(cleanup)

describe('UsageMeter', () => {
  it.each([[0, 'calm'], [69, 'calm'], [70, 'warn'], [89, 'warn'], [90, 'bad'], [100, 'bad']])(
    'band edges: %i%% is %s', (pct, band) => {
      render(<UsageMeter label="5 h" pct={pct} />)
      expect(screen.getByRole('meter')).toHaveAttribute('data-band', band)
    })

  it.each([[12, 'calm', 'bg-foreground/70'], [75, 'warn', 'bg-st-warn'], [93, 'bad', 'bg-st-bad']])(
    '%i%% is the %s band', (pct, band, fill) => {
      render(<UsageMeter label="5 h" pct={pct} />)
      const meter = screen.getByRole('meter', { name: '5 h usage' })
      expect(meter).toHaveAttribute('data-band', band)
      expect(meter.firstElementChild).toHaveClass(fill)
      expect(meter.firstElementChild).toHaveStyle({ width: `${pct}%` })
    })

  it('keeps the percentage as text and exposes it as the meter value', () => {
    render(<UsageMeter label="7 d" pct={40.4} />)
    expect(screen.getByText('40%')).toBeInTheDocument()
    const meter = screen.getByRole('meter')
    expect(meter).toHaveAttribute('aria-valuenow', '40')
    expect(meter).toHaveAttribute('aria-valuemin', '0')
    expect(meter).toHaveAttribute('aria-valuemax', '100')
  })

  it('says the band in words as well as colour', () => {
    render(<UsageMeter label="5 h" pct={95} />)
    expect(screen.getByRole('meter')).toHaveAttribute('aria-valuetext', '95%, nearly used up')
  })

  it('clamps out-of-range values', () => {
    render(<UsageMeter label="5 h" pct={140} />)
    expect(screen.getByRole('meter')).toHaveAttribute('aria-valuenow', '100')
  })

  it('draws a dash and no meter when there is no report', () => {
    render(<UsageMeter label="5 h" pct={null} />)
    expect(screen.queryByRole('meter')).toBeNull()
    expect(screen.getByText('-')).toBeInTheDocument()
  })
})
