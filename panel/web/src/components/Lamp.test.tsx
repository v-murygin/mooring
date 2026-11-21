import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render } from '@testing-library/react'

import { Lamp } from './Lamp'

afterEach(cleanup)

const lampOf = (container: HTMLElement) => container.firstElementChild as HTMLElement
const dotOf = (container: HTMLElement) => lampOf(container).lastElementChild as HTMLElement

describe('Lamp', () => {
  it('is decoration: the word beside it carries the state', () => {
    const { container } = render(<Lamp tone="blocked" />)
    expect(lampOf(container)).toHaveAttribute('aria-hidden', 'true')
  })

  it('fills its dot in its tone', () => {
    const { container } = render(<Lamp tone="running" />)
    expect(dotOf(container).className).toContain('bg-st-running-dot')
  })

  it('draws a hollow lamp as a ring in the tone with no fill', () => {
    // Ended and machine offline: the line is there, nothing is lit on it.
    const { container } = render(<Lamp tone="warn" hollow />)
    const dot = dotOf(container)
    expect(dot.className).toContain('ring-1')
    expect(dot.className).toContain('text-st-warn')
    expect(dot.className).not.toMatch(/(^|\s)bg-st-/)
  })

  it('pulses only when asked to, and stands still under reduced motion', () => {
    const { container } = render(<Lamp tone="running" motion="breathe" />)
    const dot = dotOf(container)
    expect(dot.className).toContain('animate-pulse-dot')
    expect(dot.className).toContain('motion-reduce:animate-none')
    cleanup()
    const still = render(<Lamp tone="idle" />)
    expect(still.container.querySelector('[class*="animate-"]')).toBeNull()
  })

  it('draws a lamp that is waiting on you as a plain dot, without a halo', () => {
    // Happy's dot: the orange itself is the signal, and the word beside it.
    const { container } = render(<Lamp tone="blocked" />)
    expect(lampOf(container).children).toHaveLength(1)
    expect(dotOf(container).className).toContain('bg-st-blocked-dot')
  })

  it('pings once under the dot, which itself stays still', () => {
    const { container } = render(<Lamp tone="blocked" motion="ping" />)
    const ping = container.querySelector('.animate-lamp-ping') as HTMLElement
    expect(ping).not.toBeNull()
    expect(ping.className).toContain('bg-st-blocked-dot')
    expect(dotOf(container).className).not.toContain('animate-')
  })

  it('has three sizes', () => {
    expect(lampOf(render(<Lamp tone="idle" />).container).className).toContain('size-1.5')
    cleanup()
    expect(lampOf(render(<Lamp tone="idle" size="md" />).container).className).toContain('size-2.5')
    cleanup()
    expect(lampOf(render(<Lamp tone="idle" size="lg" />).container).className).toContain('size-3')
  })
})
