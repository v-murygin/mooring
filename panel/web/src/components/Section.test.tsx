import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { Section, SectionLabel } from './Section'

afterEach(cleanup)

describe('Section', () => {
  it('boxes its contents under an eyebrow', () => {
    render(<Section title="Agent">online</Section>)
    expect(screen.getByRole('heading', { level: 2, name: 'Agent' })).toBeInTheDocument()
    expect(screen.getByText('online')).toBeInTheDocument()
  })

  it('drops to h3 where it is composed inside another screen', () => {
    // A screen composed inside another keeps its own h2 and its sections move
    // down a level, or the page reads as ten sibling sections.
    render(<Section title="Accounts" as="h3">none</Section>)
    expect(screen.getByRole('heading', { level: 3, name: 'Accounts' })).toBeInTheDocument()
  })

  it('draws the rail on the surface it introduces', () => {
    const { container } = render(<Section title="Needs input" tone="blocked">x</Section>)
    expect(container.querySelector('.border-l-st-blocked')).not.toBeNull()
  })

  it('owns no surface when it is unboxed', () => {
    const { container } = render(
      <Section title="Needs you" boxed={false}><ul><li>a session</li></ul></Section>,
    )
    expect(container.querySelector('.bg-surface')).toBeNull()
  })

  it('labels a fieldset with a legend', () => {
    render(<fieldset><SectionLabel as="legend">Where</SectionLabel></fieldset>)
    expect(screen.getByText('Where').tagName).toBe('LEGEND')
  })
})
