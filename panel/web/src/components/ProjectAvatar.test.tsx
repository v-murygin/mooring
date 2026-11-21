import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render } from '@testing-library/react'

import { ProjectAvatar } from './ProjectAvatar'

afterEach(cleanup)

const rgb = (hex: string) => {
  const n = parseInt(hex.slice(1), 16)
  return `rgb(${(n >> 16) & 255}, ${(n >> 8) & 255}, ${n & 255})`
}

const PALETTE = [
  '#955cdb', '#40a920', '#309eba', '#368ad1', '#c7508b', '#2d8659',
  '#6366f1', '#a855f7', '#0891b2', '#059669', '#7c3aed', '#0284c7',
].map(rgb)

// Happy's reds, oranges and browns: orange means "waiting on you" and red means
// "failed" here, so no avatar may wear them.
const EXCLUDED = [
  '#cc5049', '#d67722', '#8b5a2b', '#b85450', '#ea580c', '#dc2626', '#e11d48', '#7c2d12',
].map(rgb)

const colourOf = (seed: string) => {
  const { container, unmount } = render(<ProjectAvatar seed={seed} name="x" />)
  const colour = (container.firstElementChild as HTMLElement).style.backgroundColor
  unmount()
  return colour
}

describe('ProjectAvatar', () => {
  it('is decoration with the first letter of the project', () => {
    const { container } = render(<ProjectAvatar seed="1:/a/workflow" name="workflow" />)
    const avatar = container.firstElementChild as HTMLElement
    expect(avatar).toHaveAttribute('aria-hidden', 'true')
    expect(avatar.textContent).toBe('W')
  })

  it('keeps one colour for one seed', () => {
    expect(colourOf('1:/Users/me/projects/panel')).toBe(colourOf('1:/Users/me/projects/panel'))
  })

  it('picks only from the palette and never an excluded hue', () => {
    const seen = new Set<string>()
    for (let i = 0; i < 300; i++) {
      const colour = colourOf(`${i % 3}:/Users/me/projects/p${i}`)
      expect(PALETTE).toContain(colour)
      expect(EXCLUDED).not.toContain(colour)
      seen.add(colour)
    }
    // The hash spreads: 300 seeds reach most of the twelve colours.
    expect(seen.size).toBeGreaterThanOrEqual(10)
  })

  it('has three sizes and fades for an ended or offline row', () => {
    const { container, rerender } = render(<ProjectAvatar seed="s" name="p" size={28} />)
    const avatar = () => container.firstElementChild as HTMLElement
    expect(avatar().className).toContain('size-7')
    rerender(<ProjectAvatar seed="s" name="p" size={56} />)
    expect(avatar().className).toContain('size-14')
    rerender(<ProjectAvatar seed="s" name="p" faded />)
    expect(avatar().className).toContain('size-10')
    expect(avatar().className).toContain('grayscale')
    expect(avatar().className).toContain('opacity-50')
  })

  it('draws a placeholder letter for an empty name', () => {
    const { container } = render(<ProjectAvatar seed="s" name="  " />)
    expect(container.textContent).toBe('?')
  })
})
