import { afterEach, describe, expect, it } from 'vitest'
import { cleanup, render, screen } from '@testing-library/react'

import { ShimmerText } from './ShimmerText'

afterEach(cleanup)

describe('ShimmerText', () => {
  it('keeps the text as it is, so anything reading the title still reads it', () => {
    render(<ShimmerText>Fix chat dedupe</ShimmerText>)
    expect(screen.getByText('Fix chat dedupe').textContent).toBe('Fix chat dedupe')
  })

  it('sweeps only when motion is allowed, and is plain muted text otherwise', () => {
    render(<ShimmerText>Fix chat dedupe</ShimmerText>)
    const span = screen.getByText('Fix chat dedupe')
    expect(span.className).toContain('motion-safe:animate-shimmer')
    expect(span.className).toContain('motion-safe:bg-clip-text')
    expect(span.className).toContain('motion-safe:text-transparent')
    expect(span.className).toContain('motion-reduce:text-muted-foreground')
    // Nothing transparent outside the motion-safe variant: a reduced-motion
    // reader never gets invisible text.
    expect(span.className.split(' ').filter((c) => c === 'text-transparent')).toHaveLength(0)
  })

  it('takes the caller layout classes', () => {
    render(<ShimmerText className="truncate">title</ShimmerText>)
    expect(screen.getByText('title').className).toContain('truncate')
  })
})
