import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { ContextGauge } from './ContextGauge'

afterEach(cleanup)

const OLD = 'claude-sonnet-4-5' // not in the window table: a 200k window

describe('ContextGauge', () => {
  it('62% is muted, with the sentence for a reader and as the title', () => {
    const { container } = render(<ContextGauge tokens={124_000} liveModel={OLD} rowModel="sonnet" />)
    const text = 'Context about 62% used (124k of 200k tokens, estimate)'
    expect(screen.getByText(text)).toHaveClass('sr-only')
    const gauge = container.querySelector('[data-band]')!
    expect(gauge).toHaveAttribute('data-band', 'calm')
    expect(gauge).toHaveClass('text-muted-foreground')
    expect(gauge).toHaveAttribute('title', text)
    expect(screen.getByText('62%')).toBeInTheDocument()
  })

  it('75% is warn and 92% is bad, never orange', () => {
    const { container, rerender } = render(<ContextGauge tokens={150_000} liveModel={OLD} rowModel={null} />)
    const gauge = () => container.querySelector('[data-band]')!
    expect(gauge()).toHaveAttribute('data-band', 'warn')
    expect(gauge()).toHaveClass('text-st-warn')
    expect(screen.getByText('Context about 75% used (150k of 200k tokens, estimate)')).toBeInTheDocument()
    rerender(<ContextGauge tokens={184_000} liveModel={OLD} rowModel={null} />)
    expect(gauge()).toHaveAttribute('data-band', 'bad')
    expect(gauge()).toHaveClass('text-st-bad')
    expect(gauge().className).not.toMatch(/st-blocked/)
    expect(screen.getByText('Context about 92% used (184k of 200k tokens, estimate)')).toBeInTheDocument()
  })

  it('is hidden while the tokens are unknown', () => {
    const { container } = render(<ContextGauge tokens={null} liveModel={OLD} rowModel={null} />)
    expect(container).toBeEmptyDOMElement()
  })

  it('a [1m] row model measures against 1M', () => {
    render(<ContextGauge tokens={124_000} liveModel={OLD} rowModel="sonnet[1m]" />)
    expect(screen.getByText('Context about 12% used (124k of 1M tokens, estimate)')).toBeInTheDocument()
  })
})
