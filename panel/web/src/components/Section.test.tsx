import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { Section, SectionLabel } from './Section'

afterEach(cleanup)

describe('Section', () => {
  it('boxes its contents under an eyebrow', () => {
    render(<Section title="Daemon">dispatching</Section>)
    expect(screen.getByRole('heading', { level: 2, name: 'Daemon' })).toBeInTheDocument()
    expect(screen.getByText('dispatching')).toBeInTheDocument()
  })

  it('drops to h3 where it is composed inside another screen', () => {
    // Health, Schedules and Scouts keep their own h2 and their sections move
    // down a level, or /settings reads as ten sibling sections.
    render(<Section title="Locks" as="h3">none</Section>)
    expect(screen.getByRole('heading', { level: 3, name: 'Locks' })).toBeInTheDocument()
  })

  it('draws the rail on the surface it introduces', () => {
    const { container } = render(<Section title="The gate" tone="blocked">x</Section>)
    expect(container.querySelector('.border-l-st-blocked')).not.toBeNull()
  })

  it('owns no surface when it is unboxed', () => {
    const { container } = render(
      <Section title="Needs you" boxed={false}><ul><li>a task</li></ul></Section>,
    )
    expect(container.querySelector('.bg-surface')).toBeNull()
  })

  it('labels a fieldset with a legend', () => {
    render(<fieldset><SectionLabel as="legend">Where</SectionLabel></fieldset>)
    expect(screen.getByText('Where').tagName).toBe('LEGEND')
  })
})
