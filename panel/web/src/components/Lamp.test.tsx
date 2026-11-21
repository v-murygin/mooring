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
    expect(dotOf(container).className).toContain('bg-st-running')
  })

  it('draws a hollow lamp as a ring in the tone with no fill', () => {
    // Ended and machine offline: the line is there, nothing is lit on it.
    const { container } = render(<Lamp tone="warn" hollow />)
    const dot = dotOf(container)
    expect(dot.className).toContain('ring-1')
    expect(dot.className).toContain('text-st-warn')
    expect(dot.className).not.toMatch(/(^|\s)bg-st-/)
  })

  it('breathes only when asked to', () => {
    const { container } = render(<Lamp tone="running" motion="breathe" />)
    expect(container.querySelector('.animate-lamp-breathe')).not.toBeNull()
    cleanup()
    const still = render(<Lamp tone="idle" />)
    expect(still.container.querySelector('[class*="animate-"]')).toBeNull()
  })

  it('keeps a still halo on a lamp that is waiting on you', () => {
    // The halo is what makes the one magenta lamp on a screen read first.
    const { container } = render(<Lamp tone="blocked" />)
    expect(container.querySelector('.bg-st-blocked\\/35')).not.toBeNull()
  })

  it('pings once over the still halo', () => {
    const { container } = render(<Lamp tone="blocked" motion="ping" />)
    expect(container.querySelector('.animate-lamp-ping')).not.toBeNull()
    expect(container.querySelector('.bg-st-blocked\\/35')).not.toBeNull()
  })

  it('has two sizes', () => {
    expect(lampOf(render(<Lamp tone="idle" />).container).className).toContain('size-2')
    cleanup()
    expect(lampOf(render(<Lamp tone="idle" size="md" />).container).className).toContain('size-2.5')
  })
})
